"""El lector de ventanas de verdad contra una ventana de verdad.

Abre un formulario clásico de Windows con cosas que se conocen de antemano, sin
quitarle el foco a nadie, y comprueba lo que ``data/read_window.ps1`` cuenta de él.
Las demás pruebas usan una lectura escrita a mano: por eso nadie vio que el script
perdía lo seleccionado y los campos de contraseña.
"""

from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from musewin import desktop_input, screen, screen_text  # noqa: E402

SECRET = "clave-que-no-debe-salir"
FORM = r"""
Add-Type -WarningAction SilentlyContinue -ReferencedAssemblies System.Windows.Forms, System.Drawing -TypeDefinition @'
using System.Windows.Forms;
public class Quiet : Form { protected override bool ShowWithoutActivation { get { return true; } } }
'@
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$f = New-Object Quiet
$f.Text = 'Formulario de prueba'; $f.StartPosition = 'Manual'; $f.ShowInTaskbar = $false
$f.Location = New-Object Drawing.Point 80, 80; $f.ClientSize = New-Object Drawing.Size 420, 300
function Add($kind, $text, $x, $y) {
    $c = New-Object "System.Windows.Forms.$kind"; $c.Text = $text; $c.Left = $x; $c.Top = $y; $c.Width = 120; $f.Controls.Add($c); $c
}
[void](Add Button 'Guardar' 10 10)
(Add Button 'Apagado' 150 10).Enabled = $false
(Add CheckBox 'Marcada' 10 50).Checked = $true
[void](Add CheckBox 'Sin marcar' 150 50)
[void](Add TextBox 'texto normal' 10 90)
$p = Add TextBox 'SECRET' 150 90; $p.UseSystemPasswordChar = $true
$l = New-Object Windows.Forms.ListBox; $l.Left = 10; $l.Top = 130; $l.Width = 120; $l.Height = 80
[void]$l.Items.AddRange(@('uno', 'dos', 'tres')); $l.SelectedIndex = 1; $f.Controls.Add($l)
[void](Add Button 'Fuera de la ventana' 10 900)
$f.Add_Shown({ [Console]::Out.WriteLine($f.Handle.ToInt64()); [Console]::Out.Flush() })
$t = New-Object Windows.Forms.Timer; $t.Interval = 60000; $t.Add_Tick({ $f.Close() }); $t.Start()   # nunca se queda abierta
[Windows.Forms.Application]::Run($f)
""".replace("SECRET", SECRET)


@unittest.skipUnless(sys.platform == "win32", "solo Windows")
class WindowReaderTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        shell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        cls.form = subprocess.Popen([str(shell), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                                     "-Command", "-"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
        cls.addClassCleanup(cls._close)
        cls.form.stdin.write(("& {" + FORM + "}\n\n").encode("utf-8"))
        cls.form.stdin.close()
        handle = cls.form.stdout.readline().strip()
        if not handle:
            raise AssertionError("el formulario de prueba no se abrió")
        cls.handle = int(handle)
        cls.output = screen_text._run_script([cls.handle])
        cls.elements, cls.cut = screen_text.parse(cls.output)

    @classmethod
    def _close(cls) -> None:
        cls.form.kill()
        cls.form.wait(10)
        cls.form.stdout.close()

    def one(self, kind: str, name: str) -> screen_text.Element:
        found = [element for element in self.elements if (element.kind, element.name) == (kind, name)]
        self.assertEqual(len(found), 1, f"{kind} {name!r}: {self.output}")
        return found[0]

    def test_a_classic_program_is_read(self) -> None:
        self.assertEqual(self.one("Button", "Guardar").marks.replace("f", ""), "")
        self.assertIn("texto normal", [element.value for element in self.elements if element.kind == "Edit"])
        self.assertFalse(self.cut)

    def test_the_state_of_each_thing_is_told(self) -> None:
        self.assertIn("d", self.one("Button", "Apagado").marks)
        self.assertIn("c", self.one("CheckBox", "Marcada").marks)
        self.assertNotIn("c", self.one("CheckBox", "Sin marcar").marks)
        self.assertIn("s", self.one("ListItem", "dos").marks)
        self.assertNotIn("s", self.one("ListItem", "uno").marks)

    def test_a_password_never_comes_out(self) -> None:
        self.assertNotIn(SECRET, self.output)
        secret = [element for element in self.elements if "p" in element.marks]
        self.assertEqual([(element.kind, element.name, element.value) for element in secret], [("Edit", "", "")])

    def test_what_cannot_be_seen_is_not_listed(self) -> None:
        self.assertNotIn("Fuera de la ventana", self.output)

    def test_what_is_under_a_point_is_the_element_that_was_read(self) -> None:
        desktop = desktop_input.Desktop()
        button, dos = self.one("Button", "Guardar"), self.one("ListItem", "dos")
        secret = next(element for element in self.elements if "p" in element.marks)
        eye = screen_text.Eye()
        self.addCleanup(eye.close)
        for wanted in (button, dos, secret):
            x, y = wanted.left + wanted.width // 2, wanted.top + wanted.height // 2
            with screen._RealPixels():
                if desktop.at(x, y).handle != self.handle:
                    self.skipTest("otra ventana tapa el formulario de prueba")
            seen = eye.under(x, y)
            self.assertIsNotNone(seen)
            self.assertTrue(wanted.identity)
            self.assertIn((wanted.kind, wanted.name, wanted.identity),
                          [(element.kind, element.name, element.identity) for element in seen])
            self.assertNotIn(SECRET, repr(seen))

    def test_the_watcher_gives_up_instead_of_guessing(self) -> None:
        eye = screen_text.Eye()
        eye.close()
        eye.close()
        self.assertIsNone(eye.under(10, 10))

    def test_the_whole_text_never_carries_a_password(self) -> None:
        from musewin.executor_win import WindowsExecutor
        page = WindowsExecutor()._read_page("Formulario de prueba", 0)
        self.assertEqual((page.state, page.cut), ("now", False))
        self.assertIn("texto normal", page.text)
        self.assertIn("uno\ndos\ntres", page.text.replace("\r", ""))
        self.assertNotIn(SECRET, page.text)


if __name__ == "__main__":
    unittest.main()
