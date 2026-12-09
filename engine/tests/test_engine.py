"""Ejecutor, aprobaciones y servicio en Windows, sin red ni móvil.

La sesión con Muse se prueba contra la máquina de Muse simulada de las pruebas
del SDK (``FakeVm``). Se ejecuta con ``python -m unittest discover -s engine/tests``.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

STATE = tempfile.mkdtemp(prefix="musewin-test-")
os.environ["MUSEGADGET_STATE_DIR"] = STATE
os.environ.pop("MUSEGADGET_SDK_TOKEN", None)
ENGINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ENGINE))
sys.path.insert(0, str(ENGINE.parent / "vendor" / "muse-gadget-sdk" / "linux" / "tests"))

import musewin  # noqa: E402,F401
from musewin.app_link import AppLink  # noqa: E402
from musewin.approvals import ActivityLog, Approver, Decision, Request, Rules, trimmed  # noqa: E402
from musewin.executor_win import WindowsExecutor  # noqa: E402
from musewin import first_setup  # noqa: E402
from musewin.permissions import Permissions  # noqa: E402
from musewin.service_win import WindowsService, windows_guide  # noqa: E402

from musegadget import config, muse_api  # noqa: E402
from musegadget.identity import Identity  # noqa: E402

IDENTITY = Identity("02:00:00:00:00:01")


class Asker:
    """Responde a las preguntas de aprobación y recuerda qué se preguntó."""

    def __init__(self, answer: Decision = Decision.ALLOW) -> None:
        self.answer = answer
        self.asked: list[tuple[str, str]] = []
        self.requests: list[Request] = []

    def __call__(self, request: Request) -> Decision:
        self.asked.append((request.title, request.detail))
        self.requests.append(request)
        return self.answer


class ExecutorTest(unittest.TestCase):
    def setUp(self) -> None:
        self.executor = WindowsExecutor()
        self.folder = tempfile.mkdtemp(prefix="musewin-files-")

    def run_shell(self, command: str, **params) -> dict:
        result = self.executor.run("system.run", {"command": command, **params})
        self.assertTrue(result["ok"], result)
        return result["payload"]

    def test_runs_powershell_and_returns_utf8_output(self) -> None:
        payload = self.run_shell("Write-Output 'ñandú ✓'; $PSVersionTable.PSVersion.Major")
        lines = payload["stdout"].split()
        self.assertEqual(lines[:2], ["ñandú", "✓"])
        self.assertTrue(lines[2].isdigit())
        self.assertEqual((payload["exit_code"], payload["timed_out"]), (0, False))

    def test_reports_exit_code_and_stderr(self) -> None:
        payload = self.run_shell("[Console]::Error.WriteLine('fallo'); exit 3")
        self.assertEqual(payload["exit_code"], 3)
        self.assertIn("fallo", payload["stderr"])

    def test_runs_in_the_requested_folder(self) -> None:
        payload = self.run_shell("(Get-Location).Path", cwd=self.folder)
        self.assertEqual(os.path.normcase(payload["stdout"].strip()),
                         os.path.normcase(os.path.realpath(self.folder)))

    def test_a_command_over_its_time_is_stopped_with_its_children(self) -> None:
        marker = Path(self.folder) / "sigue-vivo.txt"
        child = f"Start-Sleep 4; Set-Content -LiteralPath '{marker}' -Value x"
        started = time.monotonic()
        payload = self.run_shell(
            f"Start-Process powershell -ArgumentList '-NoProfile','-Command',\"{child}\" "
            "-NoNewWindow -Wait", timeout_ms=1500)
        self.assertTrue(payload["timed_out"])
        self.assertLess(time.monotonic() - started, 20)
        time.sleep(5)
        self.assertFalse(marker.exists(), "el proceso hijo siguió vivo tras el corte")

    def test_commands_do_not_see_the_engine_credentials(self) -> None:
        with mock.patch.dict(os.environ, {"MUSEGADGET_SDK_TOKEN": "secreto"}):
            payload = self.run_shell("\"[$env:MUSEGADGET_SDK_TOKEN]\"")
        self.assertEqual(payload["stdout"].strip(), "[]")

    def test_a_missing_command_is_refused(self) -> None:
        self.assertEqual(self.executor.run("system.run", {"command": "  "}),
                         {"ok": False, "error": "command is required"})

    def test_writes_and_reads_a_file_in_chunks(self) -> None:
        path = str(Path(self.folder) / "sub" / "nota.txt")
        data = "línea uno\nlínea dos\n".encode()
        half = len(data) // 2
        first = self.executor.run("file.write", {
            "path": path, "data_b64": base64.b64encode(data[:half]).decode(), "create_parents": True})
        self.assertEqual(first["payload"]["complete"], False)
        last = self.executor.run("file.write", {
            "path": path, "data_b64": base64.b64encode(data[half:]).decode(), "offset": half,
            "final": True, "sha256": hashlib.sha256(data).hexdigest()})
        self.assertTrue(last["ok"], last)
        self.assertEqual(Path(path).read_bytes(), data)
        read = self.executor.run("file.read", {"path": path})["payload"]
        self.assertEqual((base64.b64decode(read["data_b64"]), read["eof"]), (data, True))

    def test_file_paths_must_be_absolute_windows_paths(self) -> None:
        for path in ("nota.txt", "/etc/passwd"):
            result = self.executor.run("file.read", {"path": path})
            self.assertEqual(result, {"ok": False, "error": "path must be an absolute path"})

    def test_health_describes_this_pc(self) -> None:
        health = self.executor.run("device.health", {})["payload"]
        self.assertIn("Windows", health["os"])
        self.assertGreater(health["memory_mb"]["total"], 0)
        self.assertGreater(health["uptime_s"], 0)

    def test_registers_the_windows_descriptions(self) -> None:
        specs = self.executor.specs(node_id=IDENTITY.node_id, display_name="PC", guide=windows_guide())
        self.assertEqual(sorted(specs), ["device.health", "file.read", "file.write", "system.run"])
        self.assertIn("PowerShell", specs["system.run"]["description"])
        self.assertIn("cwd", specs["system.run"]["optional"])


class ApprovalTest(unittest.TestCase):
    def test_status_commands_pass_without_asking(self) -> None:
        asker = Asker(Decision.DENY)
        for command in ("device.health", "device.guide"):
            self.assertIs(Approver(asker).check(command, {}), Decision.AUTO)
        self.assertEqual(asker.asked, [])

    def test_a_shell_command_is_shown_in_full_to_the_owner(self) -> None:
        asker = Asker()
        decision = Approver(asker).check("system.run", {"command": "Get-ChildItem", "cwd": "C:\\tmp"})
        self.assertIs(decision, Decision.ALLOW)
        self.assertEqual(asker.asked, [
            ("Muse quiere ejecutar este comando en tu PC:", "Get-ChildItem\n\nCarpeta: C:\\tmp")])

    def test_a_command_too_long_to_show_says_so(self) -> None:
        for command in ("x" * 5000, "\n".join(["Get-Date"] * 80) + "\nRemove-Item C:\\ -Recurse"):
            detail = trimmed(command)
            self.assertIn("RECORTADO", detail)
            self.assertLess(len(detail), 1800)
        self.assertEqual(trimmed("Get-Date"), "Get-Date")

    def test_approving_the_first_chunk_covers_the_rest_of_that_file(self) -> None:
        asker = Asker()
        approver = Approver(asker)
        for offset in (0, 100, 200):
            self.assertIs(approver.check("file.write", {"path": "C:\\a\\b.txt", "offset": offset}),
                          Decision.ALLOW)
        self.assertEqual(len(asker.asked), 1)
        approver.check("file.write", {"path": "C:\\a\\otro.txt", "offset": 100})
        approver.check("file.read", {"path": "C:\\a\\b.txt", "offset": 100})
        self.assertEqual(len(asker.asked), 3)

    def test_a_declined_file_does_not_let_later_chunks_through(self) -> None:
        asker = Asker(Decision.DENY)
        approver = Approver(asker)
        for offset in (0, 100):
            self.assertIs(approver.check("file.write", {"path": "C:\\a\\b.txt", "offset": offset}),
                          Decision.DENY)
        self.assertEqual(len(asker.asked), 2)

    def test_a_failing_question_means_no(self) -> None:
        def broken(request: Request) -> Decision:
            raise OSError("sin pantalla")

        with self.assertLogs("musewin.approvals", "ERROR"):
            self.assertIs(Approver(broken).check("system.run", {"command": "whoami"}), Decision.DENY)


class PermissionsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.path = Path(tempfile.mkdtemp()) / "permissions.json"

    def test_by_default_everything_is_asked_and_status_is_allowed(self) -> None:
        self.assertEqual(Permissions(self.path).as_dict(), {
            "system.run": "ask", "file.read": "ask", "file.write": "ask", "device.health": "allow"})

    def test_a_kind_turned_off_is_refused_without_asking(self) -> None:
        permissions = Permissions(self.path)
        permissions.set("file.write", "deny")
        permissions.set("device.health", "deny")
        asker = Asker()
        approver = Approver(asker, permissions=permissions)
        self.assertIs(approver.check("file.write", {"path": "C:/a.txt"}), Decision.OFF)
        self.assertIs(approver.check("device.health", {}), Decision.OFF)
        self.assertIs(approver.check("file.read", {"path": "C:/a.txt"}), Decision.ALLOW)
        self.assertEqual(len(asker.asked), 1)
        self.assertFalse(Decision.OFF.allowed)

    def test_a_kind_allowed_without_asking_never_asks(self) -> None:
        permissions = Permissions(self.path)
        permissions.set("system.run", "allow")
        asker = Asker(Decision.DENY)
        self.assertIs(Approver(asker, permissions=permissions).check("system.run", {"command": "whoami"}),
                      Decision.AUTO)
        self.assertEqual(asker.asked, [])

    def test_choices_are_saved_and_announced(self) -> None:
        changes = []
        Permissions(self.path, on_change=changes.append).set("file.read", "allow")
        self.assertEqual(changes[0]["file.read"], "allow")
        self.assertEqual(Permissions(self.path).mode("file.read"), "allow")

    def test_unknown_choices_are_refused_and_a_damaged_file_means_defaults(self) -> None:
        permissions = Permissions(self.path)
        for command, mode in (("system.run", "todo"), ("device.health", "ask"), ("otro", "allow"), (None, None)):
            self.assertFalse(permissions.set(command, mode))
        self.assertFalse(self.path.exists())
        self.path.write_text('{"system.run": "siempre", "file.write": "allow", "raro": "allow"}', encoding="utf-8")
        self.assertEqual(Permissions(self.path).as_dict(), {
            "system.run": "ask", "file.read": "ask", "file.write": "allow", "device.health": "allow"})
        self.assertEqual(Permissions(self.path).mode("comando.nuevo"), "ask")

    def test_an_answer_cannot_claim_a_setting(self) -> None:
        for forged in (Decision.AUTO, Decision.RULE, Decision.OFF):
            self.assertIs(Approver(Asker(forged)).check("system.run", {"command": "whoami"}), Decision.DENY)


class RulesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.path = Path(tempfile.mkdtemp()) / "always-allow.json"

    def test_always_allow_stops_asking_for_that_exact_command_only(self) -> None:
        asker = Asker(Decision.ALLOW_ALWAYS)
        approver = Approver(asker, Rules(self.path))
        run = {"command": "Get-Date", "cwd": "C:\\a"}
        self.assertIs(approver.check("system.run", run), Decision.ALLOW_ALWAYS)
        self.assertIs(approver.check("system.run", run), Decision.RULE)
        self.assertEqual(len(asker.asked), 1)
        for other in ({"command": "Get-Date; Remove-Item x", "cwd": "C:\\a"},
                      {"command": "Get-Date", "cwd": "C:\\b"}, {"command": "Get-Date"}):
            approver.check("system.run", other)
        self.assertEqual(len(asker.asked), 4)

    def test_rules_survive_a_restart_and_can_be_forgotten(self) -> None:
        Approver(Asker(Decision.ALLOW_ALWAYS), Rules(self.path)).check("file.read", {"path": "C:\\A\\b.txt"})
        changes = []
        rules = Rules(self.path, on_change=changes.append)
        asker = Asker(Decision.DENY)
        approver = Approver(asker, rules)
        self.assertIs(approver.check("file.read", {"path": "c:\\a\\B.TXT"}), Decision.RULE)
        rules.remove(rules.list()[0])
        self.assertEqual(changes, [[]])
        self.assertIs(approver.check("file.read", {"path": "C:\\A\\b.txt"}), Decision.DENY)

    def test_writing_files_is_never_remembered(self) -> None:
        asker = Asker(Decision.ALLOW_ALWAYS)
        rules = Rules(self.path)
        approver = Approver(asker, rules)
        for _ in range(2):
            self.assertIs(approver.check("file.write", {"path": "C:\\a\\b.txt"}), Decision.ALLOW)
        self.assertEqual((len(asker.asked), rules.list()), (2, []))
        self.assertIsNone(asker.requests[0].rule)

    def test_a_damaged_rules_file_allows_nothing(self) -> None:
        self.path.write_text('[{"command": "file.write", "text": "x", "cwd": ""}, "todo", {"command": 1}]',
                             encoding="utf-8")
        self.assertEqual(Rules(self.path).list(), [])


class AppLinkTest(unittest.TestCase):
    """El motor y la app hablan por dos tuberías, como cuando la app lo lanza."""

    def setUp(self) -> None:
        to_engine_r, to_engine_w = os.pipe()
        to_app_r, to_app_w = os.pipe()
        self.app_out = os.fdopen(to_engine_w, "wb", buffering=0)
        self.app_in = os.fdopen(to_app_r, "rb")
        self.link = AppLink(os.fdopen(to_engine_r, "rb"), os.fdopen(to_app_w, "wb", buffering=0),
                            ask_timeout_s=0.5)
        self.closed = threading.Event()
        self.link.on_closed = self.closed.set
        self.link.start()

    def answer(self, decision: str) -> dict:
        event = json.loads(self.app_in.readline())
        self.app_out.write(json.dumps({"answer": event["id"], "decision": decision}).encode() + b"\n")
        return event

    def test_the_app_answers_a_question(self) -> None:
        for answer, expected in (("allow", Decision.ALLOW), ("always", Decision.ALLOW_ALWAYS),
                                 ("deny", Decision.DENY), ("cualquier cosa", Decision.DENY)):
            results: list = []
            request = Request("system.run", "Título ñ", "Get-Date", {"command": "system.run"})
            thread = threading.Thread(target=lambda: results.append(self.link.ask(request)))
            thread.start()
            event = self.answer(answer)
            thread.join(5)
            self.assertEqual(results, [expected])
            self.assertEqual((event["event"], event["title"], event["detail"], event["can_remember"]),
                             ("ask", "Título ñ", "Get-Date", True))

    def test_no_answer_in_time_is_a_timeout_and_closes_the_question(self) -> None:
        self.assertIs(self.link.ask(Request("file.write", "t", "d")), Decision.TIMEOUT)
        asked, closed = json.loads(self.app_in.readline()), json.loads(self.app_in.readline())
        self.assertEqual((asked["can_remember"], closed), (False, {"event": "ask_closed", "id": asked["id"]}))

    def test_when_the_app_goes_away_pending_questions_are_declined(self) -> None:
        self.link._ask_timeout_s = 30
        results: list = []
        thread = threading.Thread(target=lambda: results.append(self.link.ask(Request("system.run", "t", "d"))))
        thread.start()
        self.app_in.readline()
        self.app_out.close()
        thread.join(5)
        self.assertEqual(results, [Decision.DENY])
        self.assertTrue(self.closed.wait(5))
        self.assertIs(self.link.ask(Request("system.run", "t", "d")), Decision.DENY)

    def test_other_requests_from_the_app_reach_the_engine(self) -> None:
        seen: list = []
        got = threading.Event()
        self.link.on_op = lambda message: (seen.append(message), got.set())
        self.app_out.write(b'no es json\n{"op": "forget_rule", "rule": {"command": "system.run"}}\n')
        self.assertTrue(got.wait(5))
        self.assertEqual(seen, [{"op": "forget_rule", "rule": {"command": "system.run"}}])


class RecordingExecutor(WindowsExecutor):
    def __init__(self) -> None:
        super().__init__()
        self.ran: list[str] = []

    def run(self, command: str, params: dict, timeout_ms: int | None = None) -> dict:
        self.ran.append(command)
        return super().run(command, params, timeout_ms)


class ServiceTest(unittest.TestCase):
    def service(self, asker: Asker | None, log: Path) -> tuple[WindowsService, RecordingExecutor]:
        executor = RecordingExecutor()
        service = WindowsService(
            identity=IDENTITY, executor=executor, display_name="PC",
            approver=Approver(asker) if asker else None, activity=ActivityLog(log))
        return service, executor

    def test_a_declined_command_never_runs_and_is_logged(self) -> None:
        log = Path(tempfile.mkdtemp()) / "activity.jsonl"
        off = Permissions(Path(tempfile.mkdtemp()) / "permissions.json")
        off.set("system.run", "deny")
        for asker, reason, permissions in (
                (Asker(Decision.DENY), "declined", None), (Asker(Decision.TIMEOUT), "did not answer", None),
                (None, "declined", None), (Asker(), "turned off", off)):
            service, executor = self.service(asker, log)
            if permissions is not None:
                service.approver = Approver(asker, permissions=permissions)
            result = service.run_command("system.run", {"command": "whoami"})
            self.assertFalse(result["ok"])
            self.assertIn(reason, result["error"])
            self.assertEqual(executor.ran, [])
        entries = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([e["decision"] for e in entries], ["deny", "timeout", "deny", "off"])
        self.assertEqual(entries[0]["summary"], "whoami")

    def test_an_approved_command_runs_and_is_logged(self) -> None:
        log = Path(tempfile.mkdtemp()) / "activity.jsonl"
        service, executor = self.service(Asker(), log)
        result = service.run_command("system.run", {"command": "Write-Output hola"})
        self.assertEqual(result["payload"]["stdout"].strip(), "hola")
        entry = json.loads(log.read_text(encoding="utf-8"))
        self.assertEqual((entry["command"], entry["decision"], entry["ok"]), ("system.run", "allow", True))

    def test_registers_with_muse_and_runs_an_approved_command(self) -> None:
        from test_link_client import FakeVm, Pipe

        config.save_json(config.PAIRING_FILE, {
            "access_token": "a", "refresh_token": "r", "access_token_saved_at": int(time.time())})
        vm_entry = {"is_default": True, "vm_id": "vm-1", "vm_name": "muse", "vm_auth_token": "vm-token"}
        asker = Asker()
        service, executor = self.service(asker, Path(tempfile.mkdtemp()) / "activity.jsonl")
        seen: dict = {}

        async def scenario() -> None:
            to_device, to_vm = asyncio.Queue(), asyncio.Queue()
            device_ws = Pipe(to_device, to_vm)
            vm = FakeVm(Pipe(to_vm, to_device))

            async def connect(url, **kwargs):
                return device_ws

            async def muse_side() -> None:
                await vm.handshake()
                await vm.accept_control_stream()
                register = await vm.next_message()
                seen["register"] = register["params"]
                await vm.send_message({"type": "res", "id": register["id"], "ok": True})
                await vm.send_message({"method": "link.invoke", "id": "inv-1", "command": "device.guide",
                                       "params": {}})
                seen["guide"] = await vm.next_message()
                await vm.send_message({"method": "link.invoke", "id": "inv-2", "command": "system.run",
                                       "params": {"command": "Write-Output 'desde muse'"}})
                seen["run"] = await vm.next_message()
                service.stop()

            with mock.patch("musegadget.link_client._connect_within_origin", lambda: connect), \
                    mock.patch.object(muse_api, "fetch_vms_with_status", lambda token, api: ([vm_entry], 200)):
                tasks = [asyncio.ensure_future(service.run()), asyncio.ensure_future(muse_side())]
                try:
                    await asyncio.wait_for(asyncio.gather(*tasks), 30)
                finally:
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)

        asyncio.run(scenario())
        register = seen["register"]
        self.assertEqual((register["node_id"], register["model_id"], register["metadata"]),
                         ("homelink-000001", "windows-pc", {"model_name": "Windows PC"}))
        self.assertIn("PowerShell", register["commands_v2"]["system.run"]["description"])
        self.assertIn("device.guide", register["commands_v2"])
        self.assertIn("approve every", seen["guide"]["payload"]["guide"])
        self.assertEqual(seen["run"]["id"], "inv-2")
        self.assertEqual(seen["run"]["payload"]["stdout"].strip(), "desde muse")
        self.assertEqual(len(asker.asked), 1)
        self.assertEqual(executor.ran, ["system.run"])


class FirstSetupTest(unittest.TestCase):
    """Lo que la app necesita para la primera configuración. El token es inventado."""

    TOKEN = "mgst_" + "a" * 42 + "A"

    def setUp(self) -> None:
        self.file = config.state_dir() / config.SDK_TOKEN_FILE
        self.file.unlink(missing_ok=True)
        self.addCleanup(lambda: self.file.unlink(missing_ok=True))

    def test_without_a_token_the_app_is_told_so(self) -> None:
        state = first_setup.state(IDENTITY)
        self.assertEqual((state["event"], state["has_token"], state["ble_name"]),
                         ("setup", False, IDENTITY.ble_name))

    def test_a_well_formed_token_is_saved_and_never_echoed(self) -> None:
        self.assertIsNone(first_setup.save_token("  " + self.TOKEN + "\n"))
        self.assertEqual(config.sdk_token(), self.TOKEN)
        state = first_setup.state(IDENTITY)
        self.assertTrue(state["has_token"])
        self.assertNotIn(self.TOKEN, json.dumps(state))

    def test_anything_else_is_refused_and_keeps_the_saved_token(self) -> None:
        first_setup.save_token(self.TOKEN)
        for junk in ("", "hola", "mgst_corto", self.TOKEN + "x", None, 42, ["mgst"]):
            self.assertEqual(first_setup.save_token(junk), first_setup.NOT_A_TOKEN)
        self.assertEqual(config.sdk_token(), self.TOKEN)

    def test_a_damaged_token_file_counts_as_no_token(self) -> None:
        self.file.write_text("esto no es un token\n", encoding="utf-8")
        self.assertFalse(first_setup.state(IDENTITY)["has_token"])


if __name__ == "__main__":
    unittest.main()
