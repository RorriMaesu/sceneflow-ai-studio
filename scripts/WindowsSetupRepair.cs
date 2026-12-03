using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;

partial class SceneFlowSetup {
    // Same-release repair only adds files supplied by this exact installer.
    // In particular, it never copies from the project, settings, or model directories.
    static void RepairMissingFiles() {
        var manifest = Manifest(root);
        var originals = new Dictionary<string, ReleaseFile>(StringComparer.OrdinalIgnoreCase);
        foreach (var member in manifest.files) originals.Add(member.path, member);
        var verifiedFolders = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        Dictionary<string,string> payloadHashes;
        using (var resource = Resource("SceneFlow.payloads.json"))
        using (var reader = new StreamReader(resource))
            payloadHashes = Json.Deserialize<Dictionary<string,string>>(reader.ReadToEnd());

        int restored = 0;
        foreach (var key in new[]{"SceneFlow.application.zip","SceneFlow.runtime.zip","SceneFlow.media.zip"}) {
            using (var input = Resource(key))
            using (var archive = new ZipArchive(input, ZipArchiveMode.Read, true)) {
                var missing = new List<ZipArchiveEntry>();
                foreach (var item in archive.Entries) {
                    if (item.FullName.EndsWith("/")) continue;
                    string path = SafePath(root, item.FullName);
                    string directory = Path.GetDirectoryName(path);
                    if (verifiedFolders.Add(directory)) RejectLinks(directory);
                    if (Directory.Exists(path))
                        throw new IOException("A folder uses the name of an app file. Choose a new Studio folder to install a separate copy. Your current folder is " + root);
                    if (!File.Exists(path)) {
                        missing.Add(item);
                        continue;
                    }
                    if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0)
                        throw new IOException("A linked file is in the Studio program folder. Choose a new folder to install a separate copy.");
                    ReleaseFile original;
                    if (key == "SceneFlow.application.zip" && originals.TryGetValue(item.FullName, out original) &&
                        !Valid(path, original.bytes, original.sha256))
                        throw new IOException("An installed app file has changed: " + item.FullName +
                                              ". Choose a new folder to keep this copy and install a fresh one.");
                }
                if (missing.Count == 0) continue;
                Progress("Restoring missing Studio files", 40);
                using (var source = Resource(key))
                    if (Hash(source) != payloadHashes[key])
                        throw new InvalidDataException("The installer could not verify its included files. Download a fresh copy of the full Windows installer.");
                foreach (var item in missing) {
                    string path = SafePath(root, item.FullName);
                    string dir = Path.GetDirectoryName(path);
                    RejectLinks(dir);
                    Directory.CreateDirectory(dir);
                    string temporary = Path.Combine(dir, ".sceneflow-repair-" + Guid.NewGuid().ToString("N") + ".tmp");
                    try {
                        item.ExtractToFile(temporary, false);
                        if (new FileInfo(temporary).Length != item.Length)
                            throw new IOException("A program file could not be restored completely. Check free space and try again.");
                        File.Move(temporary, path);
                        restored++;
                    } finally {
                        if (File.Exists(temporary)) File.Delete(temporary);
                    }
                }
            }
        }
        if (restored > 0) Log("Restored " + restored + " missing bundled files in " + root);
    }
}
