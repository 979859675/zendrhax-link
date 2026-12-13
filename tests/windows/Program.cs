using System.Security.Cryptography;
using System.Text.Json;
using MuseWindows;

static void Check(bool condition, string label)
{
    if (!condition) throw new Exception(label);
    Console.WriteLine("OK  " + label);
}

var data = "sample"u8.ToArray();
var digest = "sha256:" + Convert.ToHexString(SHA256.HashData(data));
const string expected = "ZendrhaxLink-Setup-0.1.35.exe";
object Asset(string name = expected, string tag = "v0.1.35", bool hash = true) => new
{
    name,
    browser_download_url = $"https://github.com/{Updater.Repository}/releases/download/{tag}/{name}",
    size = data.Length,
    digest = hash ? digest : null
};
Release Parse(params object[] assets) => Updater.Parse(JsonSerializer.Serialize(new { tag_name = "v0.1.35", assets }))!;
var release = Parse(Asset());
Check(release.CanInstall, "versión coherente");
Check(!Parse(Asset("ZendrhaxLink-Setup-0.1.32.exe")).CanInstall, "rechaza versión cruzada");
Check(!Parse(Asset(tag: "v0.1.30")).CanInstall, "rechaza ruta distinta");
Check(!Parse(Asset(), Asset()).CanInstall, "rechaza duplicados");
Check(!Parse(Asset(hash: false)).CanInstall, "exige huella");
var temp = Directory.CreateTempSubdirectory("link-checks-");
try
{
    using var stalled = new HttpClient(new FakeHandler(new StalledStream()));
    try
    {
        await Updater.DownloadAsync(release, stalled, temp.FullName, TimeSpan.FromMilliseconds(100))
            .WaitAsync(TimeSpan.FromSeconds(5));
        throw new Exception("descarga sin límite");
    }
    catch (OperationCanceledException)
    {
        Check(!temp.GetFiles().Any(), "inactividad cancela y retira el parcial");
    }
    using var client = new HttpClient(new FakeHandler(new MemoryStream(data)));
    var target = await Updater.DownloadAsync(release, client, temp.FullName, TimeSpan.FromSeconds(3));
    Check(File.ReadAllBytes(target).SequenceEqual(data), "descarga simulada íntegra");
    var history = Path.Combine(temp.FullName, "activity.jsonl");
    File.WriteAllLines(history, Enumerable.Range(0, 100000).Select(i =>
        JsonSerializer.Serialize(new { command = "file.edit", summary = i.ToString(), backup = "aa1020" })));
    var recent = ActivityHistory.Read(history, 2000);
    Check(recent.Count == 2000 && recent[0].Summary == "99999" && recent[^1].Summary == "98000"
        && recent[0].HasBackup, "100.000 entradas, límite, orden y copia");
    File.Move(history, history + ".1");
    File.WriteAllLines(history, ["{", """{"command":"file.edit","summary":"latest"}"""]);
    recent = ActivityHistory.Read(history, 3);
    Check(recent.Count == 3 && recent[0].Summary == "latest" && recent[1].Summary == "99999",
        "historial rotado y línea incompleta");
}
finally
{
    temp.Delete(recursive: true);
}

var engine = new EngineClient(new());
var pending = new HashSet<string>();
engine.Asked += question => pending.Add(question.Id);
engine.ApprovalsInvalidated += pending.Clear;
engine.Handle("""{"event":"ask","id":"abc","command":"file.read","timeout_s":120}""");
Check(pending.Count == 1, "pregunta recibida");
engine.Restart();
Check(pending.Count == 0, "reinicio invalida las preguntas");
engine.Handle("""{"event":"permissions","permissions":{"file.read":"ask"}}""");
engine.SetPermission("file.read", "allow");
engine.Handle("""{"event":"permissions","request":"old","saved":true,"permissions":{"file.read":"allow"}}""");
Check(engine.SavingPermission && engine.Permissions["file.read"] == "ask", "ignora confirmación obsoleta");
await engine.StopAsync();
