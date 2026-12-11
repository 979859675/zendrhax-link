"""El asistente de vinculación: lo que hay detrás de «Vincular» en Primeros pasos.

Windows no sabe emitir el anuncio Bluetooth que la app de Muse busca, así que
la vinculación se hace una vez con el SDK oficial dentro de WSL, prestándole
el adaptador Bluetooth unos minutos. Antes eran cinco pasos a mano en una
terminal; esto los da por el usuario, comprobando cada uno:

1. ``wsl``: WSL instalado y al día (administrador; la primera vez pide reiniciar).
2. ``linux``: un Ubuntu propio, ``MuseVincular``, que no toca los del usuario.
3. ``usbipd``: usbipd-win, que es quien presta dispositivos USB a WSL.
4. ``share``: permiso para prestar el adaptador Bluetooth (administrador).
5. ``pair``: prestar el adaptador, prepararlo, vincular con el móvil y devolverlo.

- Nada se instala ni se presta sin que el dueño lo pida desde la app; el paso
  5 necesita además su confirmación expresa (``lend``), porque Windows se
  queda sin Bluetooth mientras dura.
- **El adaptador siempre vuelve a Windows**: al acabar, al fallar y al
  cancelar. Si el motor muere a medias, queda una marca y lo devuelve al
  arrancar.
- La copia de la identidad y del token que la vinculación deja dentro del
  Linux se borra al terminar.
- A la app solo le llegan códigos y el registro técnico; los textos son suyos.
- Probado de principio a fin solo con el adaptador Realtek de un PC; con
  otros, el script pide a kernel.org el firmware que el núcleo eche en falta.
"""

from __future__ import annotations

import collections
import contextlib
import json
import logging
import os
import queue
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

from musewin import elevated

log = logging.getLogger(__name__)

DISTRO = "MuseVincular"
UBUNTU = "Ubuntu-24.04"
MIN_WSL = (2, 6, 0)             # con la que se probó: su núcleo trae el controlador btusb
WINGET_ID = "dorssel.usbipd-win"
STEPS = ("wsl", "linux", "usbipd", "share", "pair")
MARKER = "bluetooth-lent.json"
LINUX_STATE = "/var/lib/musegadget-windows"     # donde pair.sh deja la copia de identidad y token
BACK_WAIT_S = 60
AWAKE_S = 3600              # lo más que se mantiene despierto el Linux de vinculación

# Instalar WSL como administrador. El wsl.exe que trae Windows a veces solo dice que no está
# instalado (visto el 2026-12-11 en un PC nuevo, lanzado sin ventana): si no lo instala él, se
# baja el instalador oficial de Microsoft, se comprueba su firma y se instala. Sin comillas dobles.
WSL_RELEASE = "https://api.github.com/repos/microsoft/WSL/releases/latest"
_INSTALL_WSL = r"""
$ProgressPreference = 'SilentlyContinue'
$real = Join-Path $env:ProgramFiles 'WSL\wsl.exe'
if (-not (Test-Path $real)) { wsl.exe --install --no-distribution }
if (-not (Test-Path $real)) {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $arch = if ($env:PROCESSOR_ARCHITECTURE -eq 'ARM64') { 'arm64' } else { 'x64' }
    $asset = (Invoke-RestMethod -UseBasicParsing -Uri '%s').assets |
        Where-Object { $_.name -like ('wsl.*.' + $arch + '.msi') } | Select-Object -First 1
    if (-not $asset) { 'No hay instalador de WSL para este equipo.'; exit 21 }
    'Descargando ' + $asset.name + ' de github.com/microsoft/WSL (' + [int]($asset.size / 1MB) + ' MB)'
    $msi = Join-Path $env:TEMP $asset.name
    Invoke-WebRequest -UseBasicParsing -Uri $asset.browser_download_url -OutFile $msi
    $signed = Get-AuthenticodeSignature $msi
    if ($signed.Status -ne 'Valid' -or $signed.SignerCertificate.Subject -notmatch 'O=Microsoft Corporation') {
        Remove-Item $msi -Force
        'El instalador de WSL descargado no lleva la firma de Microsoft: no se instala.'; exit 22
    }
    $done = Start-Process msiexec.exe -Wait -PassThru -ArgumentList ('/i ' + [char]34 + $msi + [char]34 + ' /quiet /norestart')
    Remove-Item $msi -Force -ErrorAction SilentlyContinue
    'Instalador de WSL: codigo ' + $done.ExitCode
}
if (-not (Test-Path $real)) { 'WSL sigue sin instalarse.'; exit 23 }
& $real --install --no-distribution
$code = $LASTEXITCODE
try { 'MUSE_VMP=' + (Get-WindowsOptionalFeature -Online -FeatureName VirtualMachinePlatform -ErrorAction Stop).State }
catch { 'MUSE_VMP=Unknown' }
exit $code
""".strip() % WSL_RELEASE
# La última línea dice cómo queda el componente de Windows que WSL necesita: «Enabled» es que ya
# funciona; «EnablePending», que falta reiniciar. Cualquier otra cosa se trata como pendiente.
_VM_STATE = re.compile(r"MUSE_VMP=(\w+)")

LOG_LINES = 400
# Firmware que se sabe que pide cada adaptador (VID:PID), para no recargar el controlador de más.
KNOWN_FIRMWARE = {
    "13D3:3586": ("rtl_bt/rtl8852cu_fw_v2.bin", "rtl_bt/rtl8852cu_fw.bin", "rtl_bt/rtl8852cu_config.bin"),
}
_SETUP_PROBLEMS = {10: "packages_failed", 11: "no_btusb", 12: "no_controller", 13: "no_controller"}
_VERSION = re.compile(r"(\d+)\.(\d+)\.(\d+)")
_BUSID = re.compile(r"\d+-\d+(\.\d+)*\Z")
_VID_PID = re.compile(r"VID_([0-9A-F]{4})&PID_([0-9A-F]{4})", re.IGNORECASE)
_OPEN = re.compile(r"como (MuseGadget[\w-]*)")
_RESULT = re.compile(r"Resultado: (\w+)")
_CONTROL = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|[\x00-\x08\x0b-\x1f]")
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class Problem(Exception):
    """Algo que el dueño tiene que saber, con su código para la app."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code)
        self.code, self.detail = code, detail


class Declined(Exception):
    """El dueño rechazó el aviso de administrador de Windows."""


class Stopped(Exception):
    """El dueño canceló."""


def _text(data: bytes) -> str:
    if data.count(b"\x00") > len(data) // 4:
        return data.decode("utf-16-le", "replace")
    return data.decode("utf-8", "replace")


def _clean(line: str) -> str:
    return _CONTROL.sub("", line).strip()


class Tools:
    """El PC de verdad. Las pruebas ponen otro."""

    def __init__(self, shell: str = "powershell.exe") -> None:
        self.shell = shell

    def _env(self) -> dict:
        return {**os.environ, "WSL_UTF8": "1", "NO_COLOR": "1"}

    def run(self, argv: list[str], timeout_s: float = 60) -> tuple[int, str]:
        """Ejecuta y espera. (código de salida, lo que escribió); -1 si no arrancó o tardó demasiado."""
        try:
            done = subprocess.run(argv, capture_output=True, timeout=timeout_s, stdin=subprocess.DEVNULL,
                                  env=self._env(), creationflags=_NO_WINDOW)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return -1, type(exc).__name__
        return done.returncode, _text(done.stdout + done.stderr)

    def stream(self, argv: list[str], timeout_s: float, on_line: Callable[[str], None],
               stop: threading.Event) -> int:
        """Como ``run``, pero entrega cada línea según sale. ``Stopped`` si el dueño cancela."""
        try:
            child = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     stdin=subprocess.DEVNULL, env=self._env(), creationflags=_NO_WINDOW)
        except OSError as exc:
            on_line(f"{argv[0]}: {exc}")
            return -1
        chunks: queue.Queue[bytes | None] = queue.Queue()

        def read() -> None:
            with contextlib.suppress(OSError, ValueError):
                while True:
                    data = child.stdout.read1(4096)
                    if not data:
                        break
                    chunks.put(data)
            chunks.put(None)

        threading.Thread(target=read, daemon=True).start()
        deadline, pending, ended = time.monotonic() + timeout_s, b"", False
        while not ended:
            try:
                data = chunks.get(timeout=0.2)
            except queue.Empty:
                data = b""
            if data is None:
                ended, data = True, b"\n"
            pending += data
            *lines, pending = re.split(rb"[\r\n]+", pending)
            for raw in lines:
                line = _clean(_text(raw))
                if any(char.isalnum() for char in line):    # sin las barras de progreso
                    on_line(line)
            if not ended and (stop.is_set() or time.monotonic() > deadline):
                subprocess.run(["taskkill", "/PID", str(child.pid), "/T", "/F"], capture_output=True,
                               creationflags=_NO_WINDOW)
                child.wait(10)
                if stop.is_set():
                    raise Stopped()
                return -1
        try:
            return child.wait(10)
        except subprocess.TimeoutExpired:
            return -1

    def hold(self, argv: list[str]) -> subprocess.Popen | None:
        """Deja un programa en marcha, sin esperar por él, hasta ``release``."""
        try:
            return subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    stdin=subprocess.DEVNULL, env=self._env(), creationflags=_NO_WINDOW)
        except OSError:
            return None

    def release(self, held: subprocess.Popen | None) -> None:
        if held is not None and held.poll() is None:
            subprocess.run(["taskkill", "/PID", str(held.pid), "/T", "/F"], capture_output=True,
                           creationflags=_NO_WINDOW)

    def admin(self, command: str, timeout_s: float) -> tuple[int, str]:
        """Una orden de PowerShell como administrador, con el aviso de Windows por medio."""
        try:
            result = elevated.run("$env:WSL_UTF8 = '1'; " + command, str(Path.home()), timeout_s, self.shell)
        except elevated.Declined:
            raise Declined() from None
        except elevated.Failed as exc:
            raise Problem("admin_failed", str(exc)) from None
        if result.get("error"):
            raise Problem("admin_failed", str(result["error"]))
        code = -1 if result.get("timed_out") else int(result.get("exit_code", -1))
        return code, f"{result.get('stdout', '')}\n{result.get('stderr', '')}".strip()

    def wsl_installed(self) -> bool:
        # Sin WSL, el wsl.exe de Windows se queda esperando una tecla para instalarlo: no se le pregunta.
        return (Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "WSL" / "wsl.exe").is_file()

    def usbipd(self) -> str | None:
        found = shutil.which("usbipd")
        if found:
            return found
        # Recién instalado, el PATH de este proceso todavía no lo tiene.
        usual = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "usbipd-win" / "usbipd.exe"
        return str(usual) if usual.is_file() else None

    def has_winget(self) -> bool:
        return shutil.which("winget") is not None

    def _powershell(self, script: str) -> str:
        code, out = self.run([self.shell, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
                              "[Console]::OutputEncoding = [Text.Encoding]::UTF8; " + script], 40)
        return out if code == 0 else ""

    def radios(self) -> list[dict]:
        """Los adaptadores Bluetooth que Windows tiene ahora: ``instance``, ``name`` y ``status``."""
        out = self._powershell(
            "ConvertTo-Json -Compress -InputObject @(Get-PnpDevice -Class Bluetooth -PresentOnly "
            "-ErrorAction SilentlyContinue | Where-Object { $_.InstanceId -notmatch '^(BTH|SWD)' } | "
            "ForEach-Object { @{ instance = $_.InstanceId; name = $_.FriendlyName; status = \"$($_.Status)\" } })")
        try:
            found = json.loads(out.strip() or "[]")
        except ValueError:
            return []
        return [radio for radio in found if isinstance(radio, dict) and radio.get("instance")]

    def status(self, instance: str) -> str:
        """Cómo ve Windows ese dispositivo: ``OK``, ``Error``… o vacío si no está."""
        quoted = instance.replace("'", "''")
        return self._powershell(f"\"$((Get-PnpDevice -InstanceId '{quoted}' -ErrorAction SilentlyContinue).Status)\"").strip()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


def scripts_dir() -> Path:
    """``engine/tools/wsl``, tanto en el proyecto como instalado."""
    return Path(__file__).resolve().parent.parent / "tools" / "wsl"


def unix_path(path: Path) -> str:
    """Una ruta de Windows tal como se ve desde WSL (``/mnt/c/...``)."""
    text = str(path)
    if len(text) < 3 or text[1] != ":" or not text[0].isalpha():
        raise Problem("bad_location", text)
    return f"/mnt/{text[0].lower()}/" + text[3:].replace("\\", "/")


class Assistant:
    """Lleva la vinculación paso a paso. Una sola tarea a la vez, en su propio hilo."""

    def __init__(self, tools: Tools, folder: Path, state_dir: Path, has_token: Callable[[], bool],
                 paired: Callable[[], bool], on_change: Callable[[dict], None] | None = None,
                 on_log: Callable[[list[str]], None] | None = None, on_paired: Callable[[], None] | None = None,
                 scripts: Path | None = None) -> None:
        self.tools, self.folder, self.state_dir = tools, folder, state_dir
        self.has_token, self.paired = has_token, paired
        self.on_change, self.on_log, self.on_paired = on_change, on_log, on_paired
        self.scripts = scripts or scripts_dir()
        self.log: collections.deque[str] = collections.deque(maxlen=LOG_LINES)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._facts: dict | None = None
        self._busy = False
        self._running: str | None = None
        self._failed: str | None = None
        self._stage: str | None = None
        self._problem: dict | None = None
        self._ready = False
        self._restart = False
        self._phone_name = ""
        self._bluetooth = "ok"
        self._just_paired = False

    # ------------------------------------------------------------ lo que ve la app

    def snapshot(self) -> dict:
        facts = self._facts or {}
        adapter = facts.get("adapter") or {}
        return {
            "event": "pairing",
            "known": self._facts is not None,
            "steps": [{"id": step, "state": self._state(step)} for step in STEPS],
            "busy": self._busy, "stage": self._stage, "ready": self._ready, "problem": self._problem,
            "phone_name": self._phone_name, "adapter": adapter.get("name") or "",
            "restart": self._restart, "bluetooth": self._bluetooth, "linux": bool(facts.get("linux")),
            "paired": bool(facts.get("paired")), "just_paired": self._just_paired,
        }

    def _state(self, step: str) -> str:
        if self._running == step:
            return "running"
        if self._failed == step:
            return "failed"
        return "done" if self._done(step) else "todo"

    def _done(self, step: str) -> bool:
        facts = self._facts or {}
        if step == "wsl":
            return bool(facts.get("wsl", {}).get("ok"))
        if step == "linux":
            return bool(facts.get("linux"))
        if step == "usbipd":
            return bool(facts.get("usbipd"))
        if step == "share":
            return bool(facts.get("adapter", {}).get("shared"))
        return bool(facts.get("paired"))

    def _emit(self) -> None:
        if self.on_change is not None:
            self.on_change(self.snapshot())

    def _say(self, text: str) -> None:
        lines = [line for line in (_clean(raw) for raw in str(text).splitlines()) if line]
        if not lines:
            return
        self.log.extend(lines)
        if self.on_log is not None:
            self.on_log(lines)

    def _tail(self, count: int = 3) -> str:
        return " / ".join(list(self.log)[-count:])[:600]

    # ------------------------------------------------------------ mirar

    def _marker(self) -> dict | None:
        try:
            value = json.loads((self.folder / MARKER).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return value if isinstance(value, dict) and _BUSID.match(str(value.get("busid", ""))) else None

    def look(self) -> dict:
        """Qué hay ya en este PC. No cambia nada."""
        tools = self.tools
        version = None
        if tools.wsl_installed():
            code, out = tools.run(["wsl.exe", "--version"], 30)
            found = _VERSION.search(out) if code == 0 else None
            version = tuple(int(part) for part in found.groups()) if found else None
        linux = False
        if version is not None:
            code, out = tools.run(["wsl.exe", "--list", "--quiet"], 30)
            linux = code == 0 and DISTRO.lower() in {line.strip().lower() for line in out.splitlines()}
        usbipd, devices = tools.usbipd(), []
        if usbipd:
            code, out = tools.run([usbipd, "state"], 30)
            with contextlib.suppress(ValueError, AttributeError):
                devices = [device for device in json.loads(out).get("Devices", []) if isinstance(device, dict)]
        facts = {
            "wsl": {"installed": version is not None, "ok": version is not None and version >= MIN_WSL},
            "linux": linux, "usbipd": usbipd,
            "adapter": self._adapter(tools.radios(), devices),
            "token": self.has_token(), "paired": self.paired(),
        }
        self._facts = facts
        adapter = facts["adapter"]
        if adapter["lent"]:
            self._bluetooth = "lent"
        elif adapter["usb"] and adapter["instance"] and not adapter["working"]:
            self._bluetooth = "broken"          # está en Windows, pero Windows no lo arranca
        else:
            self._bluetooth = "ok"
        return facts

    def _adapter(self, radios: list[dict], devices: list[dict]) -> dict:
        by_instance = {str(device.get("InstanceId", "")).upper(): device for device in devices}
        usb = [radio for radio in radios if str(radio["instance"]).upper().startswith("USB\\")]
        usb.sort(key=lambda radio: radio.get("status") != "OK")
        marker = self._marker()
        if usb:
            instance, name = usb[0]["instance"], usb[0].get("name") or "Bluetooth"
        elif marker:        # prestado a WSL: Windows ya no lo ve como Bluetooth
            instance, name = str(marker.get("instance", "")), str(marker.get("name", "")) or "Bluetooth"
        else:
            instance, name = "", (radios[0].get("name") or "Bluetooth") if radios else ""
        device = by_instance.get(instance.upper()) if instance else None
        if device is None and not usb:
            # Prestado sin que lo sepamos (a mano, o se borró la marca): se reconoce por su nombre.
            device = next((one for one in devices if one.get("ClientIPAddress")
                           and "bluetooth" in str(one.get("Description", "")).lower()), None)
            if device is not None:
                instance, name = str(device.get("InstanceId", "")), str(device.get("Description", ""))
        busid = str(device.get("BusId", "")) if device else ""
        return {
            "found": bool(radios) or device is not None, "usb": bool(usb) or device is not None,
            "working": bool(usb) and usb[0].get("status") == "OK",
            "name": name, "instance": instance, "busid": busid if _BUSID.match(busid) else "",
            "shared": bool(device and device.get("PersistedGuid")),
            "lent": bool(device and device.get("ClientIPAddress")),
        }

    # ------------------------------------------------------------ órdenes de la app

    def refresh(self) -> None:
        """Vuelve a mirar y se lo cuenta a la app."""
        if not self._begin_task(lambda: None):
            self._emit()

    def start(self, lend: bool = False, force: bool = False) -> bool:
        """Da los pasos que falten. Sin ``lend`` se para antes de prestar el Bluetooth."""
        return self._begin_task(lambda: self._work(lend, force))

    def give_back(self) -> bool:
        return self._begin_task(self._return_now)

    def remove_linux(self) -> bool:
        return self._begin_task(self._remove_linux)

    def recover(self) -> bool:
        """Al arrancar: si el motor murió con el Bluetooth prestado, lo devuelve."""
        if self._marker() is None:
            return False
        return self._begin_task(self._return_now)

    def cancel(self) -> None:
        self._stop.set()

    def wait(self, timeout_s: float = 30) -> None:
        thread = self._thread
        if thread is not None:
            thread.join(timeout_s)

    def _begin_task(self, task: Callable[[], None]) -> bool:
        with self._lock:
            if self._busy:
                return False
            self._busy = True
            self._stop.clear()

        def body() -> None:
            try:
                task()
            except Exception:       # noqa: BLE001 - que el hilo no muera sin avisar a la app
                log.exception("pairing assistant: unexpected failure")
                self._problem = {"code": "unexpected", "detail": "", "step": self._running or ""}
            finally:
                self._running = self._stage = None
                with contextlib.suppress(Exception):
                    self.look()
                self._busy = False
                self._emit()

        self._thread = threading.Thread(target=body, name="pairing-assistant", daemon=True)
        self._thread.start()
        return True

    # ------------------------------------------------------------ los pasos

    def _work(self, lend: bool, force: bool) -> None:
        self._problem, self._failed, self._ready, self._just_paired = None, None, False, False
        self._phone_name = ""
        self._emit()
        try:
            facts = self.look()
            if not facts["token"]:
                raise Problem("no_token")
            for step in STEPS[:-1]:
                self._check_stop()
                if self._done(step):
                    continue
                self._running = step
                self._emit()
                log.info("pairing assistant: step %s", step)
                getattr(self, "_do_" + step)()
                self.look()
                if not self._done(step):
                    raise Problem(step + "_failed", self._tail())
                self._running = None
                self._emit()
            if self._facts["paired"] and not force:
                return
            if not lend:
                self._ready = True      # todo preparado: falta que el dueño acepte prestar el Bluetooth
                return
            self._check_stop()
            self._running = "pair"
            self._emit()
            log.info("pairing assistant: step pair")
            self._do_pair(force)
        except Declined:
            self._problem = {"code": "declined", "detail": "", "step": self._running or ""}
        except Stopped:
            self._problem = {"code": "cancelled", "detail": "", "step": self._running or ""}
        except Problem as problem:
            if problem.code != "restart_needed":
                self._failed = self._running
            log.info("pairing assistant: stopped at %s: %s", self._running, problem.code)
            self._problem = {"code": problem.code, "detail": problem.detail, "step": self._running or ""}

    def _check_stop(self) -> None:
        if self._stop.is_set():
            raise Stopped()

    def _do_wsl(self) -> None:
        installed = self._facts["wsl"]["installed"]
        code, out = self.tools.admin("wsl.exe --update" if installed else _INSTALL_WSL, 3600)
        found = _VM_STATE.search(out)
        state = found.group(1) if found else ""
        self._say(_VM_STATE.sub("", out))
        # Que el instalador diga que acabó no basta: se mira si WSL está de verdad.
        if not self.tools.wsl_installed() or (code != 0 and (installed or state not in ("Enabled", "EnablePending"))):
            raise Problem("wsl_failed", self._tail(4))
        if not installed and state != "Enabled":
            # Windows termina de activar sus componentes al reiniciar: hasta entonces WSL no arranca.
            # Solo se pide si lo tiene pendiente (o no se sabe): en muchos PC ya estaban activos.
            self._restart = True
            raise Problem("restart_needed")

    def _do_linux(self) -> None:
        code = self.tools.stream(["wsl.exe", "--install", UBUNTU, "--name", DISTRO, "--no-launch"], 3600,
                                 self._say, self._stop)
        if code != 0:
            raise Problem("linux_failed", self._tail())
        code, out = self.tools.run(self._in_linux("true"), 300)
        if code != 0:
            self._say(out)
            raise Problem("linux_failed", self._tail())

    def _do_usbipd(self) -> None:
        if not self.tools.has_winget():
            raise Problem("no_winget")
        code = self.tools.stream(
            ["winget", "install", "--exact", "--id", WINGET_ID, "--source", "winget", "--accept-source-agreements",
             "--accept-package-agreements", "--disable-interactivity"], 1800, self._say, self._stop)
        if code != 0 and not self.tools.usbipd():
            raise Problem("usbipd_failed", self._tail())

    def _do_share(self) -> None:
        adapter, usbipd = self._facts["adapter"], self._facts["usbipd"]
        if not adapter["found"]:
            raise Problem("no_bluetooth")
        if not adapter["usb"] or not adapter["busid"]:
            raise Problem("not_usb", adapter["name"])
        if "'" in usbipd:
            raise Problem("bad_location", usbipd)
        code, out = self.tools.admin(f"& '{usbipd}' bind --busid {adapter['busid']}", 180)
        self._say(out)
        if code != 0:
            raise Problem("share_failed", self._tail())

    def _in_linux(self, *command: str) -> list[str]:
        return ["wsl.exe", "-d", DISTRO, "-u", "root", "--exec", *command]

    def _do_pair(self, force: bool) -> None:
        adapter, usbipd = self._facts["adapter"], self._facts["usbipd"]
        if not adapter["busid"] or not usbipd:
            raise Problem("not_usb", adapter["name"])
        setup = unix_path(self.scripts / "setup-bluetooth.sh")
        pair = unix_path(self.scripts / "pair.sh")
        state = unix_path(self.state_dir)
        found = _VID_PID.search(adapter["instance"])
        firmware = KNOWN_FIRMWARE.get(f"{found.group(1)}:{found.group(2)}".upper(), ()) if found else ()
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / MARKER).write_text(json.dumps(
            {"busid": adapter["busid"], "instance": adapter["instance"], "name": adapter["name"]}), encoding="utf-8")
        outcome, awake = "", None
        try:
            self._stage, self._bluetooth = "lending", "lent"
            self._emit()
            awake = self._wake_linux()
            code, out = self.tools.run([usbipd, "attach", "--wsl", DISTRO, "--busid", adapter["busid"]], 180)
            self._say(out)
            if code != 0:
                raise Problem("lend_failed", self._tail())
            self._check_stop()

            self._stage = "preparing"
            self._emit()
            code = self.tools.stream(self._in_linux("sh", setup, *firmware), 1200, self._say, self._stop)
            if code != 0:
                raise Problem(_SETUP_PROBLEMS.get(code, "prepare_failed"), self._tail(4))
            self._check_stop()

            self.tools.run(self._in_linux("rm", "-rf", LINUX_STATE), 60)

            def on_line(line: str) -> None:
                nonlocal outcome
                self._say(line)
                opened, result = _OPEN.search(line), _RESULT.search(line)
                if opened:
                    self._phone_name = opened.group(1).rstrip(".")
                    self._emit()
                if result:
                    outcome = result.group(1)

            self._stage = "phone"
            self._emit()
            code = self.tools.stream(self._in_linux("sh", pair, state, *(["--force"] if force else [])), 900,
                                     on_line, self._stop)
            if outcome == "invalid_sdk_token":
                raise Problem("invalid_token")
            if outcome == "window_closed":
                raise Problem("window_closed")
            if code != 0 or outcome != "paired":
                raise Problem("pair_failed", self._tail(4))
            self._just_paired = True
            log.info("pairing assistant: paired")
        finally:
            self._stage = "returning"
            self._emit()
            self._clean_linux()
            self._return(adapter["busid"], adapter["instance"])
            self._rest_linux(awake)
        if self.on_paired is not None:
            self.on_paired()

    def _wake_linux(self):
        """usbipd solo presta a un Linux en marcha, y WSL apaga el que no tiene nada abierto."""
        held = self.tools.hold(self._in_linux("sleep", str(AWAKE_S)))
        for _ in range(30):
            code, out = self.tools.run(["wsl.exe", "--list", "--running", "--quiet"], 30)
            if code == 0 and DISTRO.lower() in {line.strip().lower() for line in out.splitlines()}:
                return held
            self.tools.sleep(1)
        # No arranca (lo típico: Windows aún no ha reiniciado tras instalar WSL). Que se vea por qué.
        code, out = self.tools.run(self._in_linux("true"), 120)
        self._say(out)
        self.tools.release(held)
        raise Problem("linux_asleep", self._tail(4))

    def _rest_linux(self, held=None) -> None:
        """El Linux de vinculación no se queda encendido: solo es suyo, apagarlo no toca otros."""
        self.tools.release(held)
        self.tools.run(["wsl.exe", "--terminate", DISTRO], 60)

    def _clean_linux(self) -> None:
        """Nada de la vinculación se queda corriendo ni guardado dentro del Linux."""
        self.tools.run(self._in_linux("pkill", "-f", "pair_wsl.py"), 30)
        self.tools.run(self._in_linux("rm", "-rf", LINUX_STATE), 60)

    def _return(self, busid: str, instance: str) -> None:
        """Devuelve el adaptador a Windows y espera a que vuelva a funcionar."""
        usbipd = self.tools.usbipd()
        if usbipd:
            code, out = self.tools.run([usbipd, "detach", "--busid", busid], 90)
            self._say(out)
        waited = 0.0
        while True:
            status = self.tools.status(instance) if instance else "OK"
            if status == "OK" or waited >= BACK_WAIT_S:
                break
            self.tools.sleep(3)
            waited += 3
        if status == "OK":
            self._bluetooth = "ok"
            with contextlib.suppress(OSError):
                (self.folder / MARKER).unlink()
            log.info("pairing assistant: the Bluetooth adapter is back in Windows")
            return
        self.look()
        if self._facts["adapter"]["lent"]:
            self._bluetooth = "lent"            # sigue prestado: la marca se queda para reintentar
        else:
            self._bluetooth = "broken"          # devuelto, pero Windows no lo arranca
            with contextlib.suppress(OSError):
                (self.folder / MARKER).unlink()
        log.warning("pairing assistant: the Bluetooth adapter did not come back cleanly (%s, %s)",
                    self._bluetooth, status or "absent")

    def _return_now(self) -> None:
        marker = self._marker()
        adapter = self.look()["adapter"]
        busid = (marker or {}).get("busid") or adapter["busid"]
        instance = (marker or {}).get("instance") or adapter["instance"]
        if not busid:
            return
        self._stage = "returning"
        self._emit()
        linux = self._facts["linux"]
        if linux:
            self._clean_linux()
        self._return(str(busid), str(instance))
        if linux:
            self._rest_linux()

    def _remove_linux(self) -> None:
        if self._facts is None:
            self.look()
        if self._facts["adapter"]["lent"]:
            self._return_now()
        code, out = self.tools.run(["wsl.exe", "--unregister", DISTRO], 300)
        self._say(out)
