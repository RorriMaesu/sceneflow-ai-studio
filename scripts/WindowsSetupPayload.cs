using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Reflection;

partial class SceneFlowSetup {
    static readonly Assembly Source=typeof(SceneFlowSetup).Assembly;
    static readonly bool HasPayload=Source.GetManifestResourceInfo("SceneFlow.application.zip")!=null;
    const long MinimumInstallSpace=750L*1024*1024;
    internal sealed class Destination {
        internal string Path, Note;
        internal bool Installed;
    }
    static string releaseFingerprint;
    static string ReleaseFingerprint() {
        if(releaseFingerprint==null)using(var input=Resource("SceneFlow.application.zip"))
        using(var zip=new ZipArchive(input,ZipArchiveMode.Read))using(var manifest=zip.GetEntry("release-manifest.json").Open())
            releaseFingerprint=Hash(manifest);
        return releaseFingerprint;
    }
    static bool SameRelease(string folder) {
        var file=new FileInfo(Path.Combine(folder,"release-manifest.json"));
        if(!file.Exists || file.Length>1024*1024)return false;
        using(var input=file.OpenRead())return Hash(input)==ReleaseFingerprint();
    }
    static bool LooksLikeStudio(string folder) {
        return File.Exists(Path.Combine(folder,"release-manifest.json")) ||
            (File.Exists(Path.Combine(folder,"backend","launch.py")) &&
             (File.Exists(Path.Combine(folder,"START_STUDIO.bat")) || File.Exists(Path.Combine(folder,"database","studio.sqlite3"))));
    }
    static void RequireInstallSpace(string path) {
        var drive=new DriveInfo(Path.GetPathRoot(path));
        if(drive.AvailableFreeSpace<MinimumInstallSpace)
            throw new IOException("Drive "+drive.Name.TrimEnd('\\')+" needs at least 750 MB free. Choose another drive or free up space.");
    }
    static bool PersonalFolder(string path) {
        // An empty Downloads or Desktop is still a container for the user's other files.
        if(String.Equals(Path.GetFileName(path),"Downloads",StringComparison.OrdinalIgnoreCase))return true;
        var locations=new[]{Environment.SpecialFolder.DesktopDirectory,Environment.SpecialFolder.MyDocuments,
            Environment.SpecialFolder.MyMusic,Environment.SpecialFolder.MyPictures,Environment.SpecialFolder.MyVideos,
            Environment.SpecialFolder.UserProfile};
        return locations.Any(location=>String.Equals(path,Environment.GetFolderPath(location),StringComparison.OrdinalIgnoreCase));
    }
    internal static Destination PlanDestination(string text) {
        string value=(text??"").Trim().Trim('"');
        if(value.Length<3 || !Char.IsLetter(value[0]) || value[1]!=':' || (value[2]!='\\' && value[2]!='/'))
            throw new IOException("Choose a folder on this PC. You can pick a whole drive with Browse.");
        string selected=Path.GetFullPath(value),drive=Path.GetPathRoot(selected);
        if(!Directory.Exists(drive))throw new IOException("This drive is unavailable. Reconnect it or choose another drive.");
        if(File.Exists(selected))throw new IOException("That is a file. Use Browse to select a folder or drive.");
        RejectLinks(selected);
        bool isDrive=String.Equals(selected.TrimEnd('\\'),drive.TrimEnd('\\'),StringComparison.OrdinalIgnoreCase);
        if(!isDrive)selected=selected.TrimEnd('\\');
        bool existingStudio=!isDrive&&LooksLikeStudio(selected);
        if(existingStudio&&SameRelease(selected))
            return new Destination{Path=selected,Installed=true,Note="This version is already here. Open it to return to your projects."};
        string target=selected,note="SceneFlow will open in your browser after installation.";
        if(existingStudio || isDrive || PersonalFolder(selected) || (Directory.Exists(selected)&&Directory.EnumerateFileSystemEntries(selected).Any())) {
            string parent=existingStudio?Path.GetDirectoryName(selected):selected;
            string version=Source.GetName().Version.ToString(3);
            string name=existingStudio?"SceneFlow Studio "+version:"SceneFlow Studio";
            string stem=Path.Combine(parent,name);
            for(int i=1;;i++) {
                target=i==1?stem:stem+" ("+i+")";
                if(File.Exists(target))continue;
                RejectLinks(target);
                if(!Directory.Exists(target)||!Directory.EnumerateFileSystemEntries(target).Any())break;
                if(SameRelease(target))return new Destination{Path=target,Installed=true,Note="Open the Studio already installed here to return to its projects."};
            }
            note=existingStudio?"A separate copy will be installed beside your older Studio. Its projects stay in the older copy.":
                "Setup will create its own folder here. Your other files stay in place.";
        }
        RequireInstallSpace(target);
        return new Destination{Path=target,Note=note};
    }
    static string DefaultDestination() {
        var local=Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        var installerFolder=Path.GetDirectoryName(Source.Location);
        var appDrive=Path.GetPathRoot(installerFolder);
        if(!String.Equals(appDrive,Path.GetPathRoot(local),StringComparison.OrdinalIgnoreCase))
            return Path.Combine(installerFolder,"SceneFlow Studio");
        return Path.Combine(local,"SceneFlow Studio");
    }
    public class ReleaseFile {public string path {get;set;} public long bytes {get;set;} public string sha256 {get;set;}}
    public class ReleaseList {public int schema {get;set;} public string version {get;set;} public ReleaseFile[] files {get;set;}}
    static void RejectLinks(string target) {
        for(var d=new DirectoryInfo(target);d!=null;d=d.Parent) {
            if(d.Exists&&(d.Attributes&FileAttributes.ReparsePoint)!=0)
                throw new IOException("Choose a real installation folder. A linked directory occurs at "+d.FullName);
        }
    }
    static string SafePath(string target,string name) {
        string clean=name.TrimEnd('/');
        if(clean.Length==0 || clean.Contains('\\') || clean.Contains(':') || Path.IsPathRooted(clean))
            throw new InvalidDataException("Invalid path inside a setup archive.");
        foreach(var part in clean.Split('/')) {
            if(part.Length==0 || part=="." || part==".." || part.EndsWith(".") || part.EndsWith(" ") || part.IndexOfAny(Path.GetInvalidFileNameChars())>=0)
                throw new InvalidDataException("Invalid filename in a setup archive.");
        }
        string full=Path.GetFullPath(Path.Combine(target,clean.Replace('/','\\')));
        if(!full.StartsWith(Path.GetFullPath(target).TrimEnd('\\')+"\\",StringComparison.OrdinalIgnoreCase))
            throw new InvalidDataException("An archive entry left its destination.");
        return full;
    }
    static Stream Resource(string key) {
        var stream=Source.GetManifestResourceStream(key);
        if(stream==null)throw new InvalidDataException("This setup is incomplete. Download the full SceneFlow-Setup.exe again.");
        return stream;
    }
    static void Extract(Stream input,string destination,string requiredPrefix,bool replace) {
        Directory.CreateDirectory(destination);
        using(var zip=new ZipArchive(input,ZipArchiveMode.Read,true)) {
            long count=0;var names=new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            if(zip.Entries.Count==0 || zip.Entries.Count>30000)throw new InvalidDataException("Unexpected setup archive size.");
            foreach(var entry in zip.Entries) {
                var name=entry.FullName;
                string path=SafePath(destination,name);
                if(!name.StartsWith(requiredPrefix,StringComparison.Ordinal)||!names.Add(name)||((entry.ExternalAttributes>>16)&0xF000)==0xA000)
                    throw new InvalidDataException("Unexpected entry in the setup archive: "+name);
                count=checked(count+entry.Length);
                if(count>1536L*1024*1024)throw new InvalidDataException("This archive exceeds its reviewed extraction size.");
                if(name.EndsWith("/")){Directory.CreateDirectory(path);continue;}
                Directory.CreateDirectory(Path.GetDirectoryName(path));
                if(replace)RejectLinks(Path.GetDirectoryName(path));
                if(File.Exists(path) && (File.GetAttributes(path)&FileAttributes.ReparsePoint)!=0)
                    throw new IOException("A linked file cannot be replaced: "+path);
                entry.ExtractToFile(path,replace);
            }
        }
    }
    static ReleaseList Manifest(string folder) {
        return Json.Deserialize<ReleaseList>(File.ReadAllText(Path.Combine(folder,"release-manifest.json")));
    }
    static void ValidateApp(string folder,ReleaseList manifest) {
        if(manifest==null || manifest.schema!=1 || manifest.files==null || manifest.files.Length<5)
            throw new InvalidDataException("Invalid application manifest.");
        var names=new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach(var file in manifest.files) {
            var path=SafePath(folder,file.path);
            if(!names.Add(file.path)||!Valid(path,file.bytes,file.sha256))
                throw new InvalidDataException("Application file could not be verified: "+file.path);
        }
        foreach(string needed in new[]{"SceneFlowSetup.exe","backend/launch.py","backend/studio/config.py","frontend/dist/index.html","backend/bootstrap-lock.txt"})
            if(!names.Contains(needed))throw new InvalidDataException("Setup is missing "+needed);
    }
    static void InstallPayload() {
        Progress("Checking the installation folder",6);
        RejectLinks(root);
        if(File.Exists(root))throw new IOException(root+" is a file. Choose a folder.");
        string parent=Path.GetDirectoryName(root);
        var previous=At("release-manifest.json");
        var contents=Directory.Exists(root)&&Directory.EnumerateFileSystemEntries(root).Any();
        if(contents) {
            if(!File.Exists(previous))
                throw new IOException("This folder already has files. Choose an empty Studio folder or open the installer and select where to put a new copy.");
            using(var input=Resource("SceneFlow.application.zip"))using(var app=new ZipArchive(input,ZipArchiveMode.Read)) {
                var entry=app.GetEntry("release-manifest.json");
                if(entry==null)throw new InvalidDataException("The release does not contain an application manifest.");
                using(var original=entry.Open())using(var installed=File.OpenRead(previous))
                    if(Hash(original)!=Hash(installed))throw new IOException("A different Studio release lives here. Choose a new folder. Back up your projects in the older release, then restore their bundles in the new Studio.");
            }
            RepairMissingFiles();
            Log("Reopening the installed release in "+root);
            return;
        }
        // Validate the application and both pinned tools before publishing any files into the chosen folder.
        RequireInstallSpace(root);
        Directory.CreateDirectory(parent);
        string stage=Path.Combine(parent,".sceneflow-install-"+Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(stage);
        try {
            Dictionary<string,string> hashes;
            using(var resource=Resource("SceneFlow.payloads.json"))using(var reader=new StreamReader(resource))
                hashes=Json.Deserialize<Dictionary<string,string>>(reader.ReadToEnd());
            string[] keys={"SceneFlow.application.zip","SceneFlow.runtime.zip","SceneFlow.media.zip"};
            string[] labels={"Installing SceneFlow and the practice film","Installing the programs SceneFlow needs","Installing the tools that save your videos"};
            string[] prefixes={"","tools/sceneflow-base/","tools/ffmpeg/portable/sceneflow-windows/"};
            for(int i=0;i<keys.Length;i++) {
                Progress(labels[i],12+19*i);
                using(var input=Resource(keys[i])) {
                    if(!hashes.ContainsKey(keys[i]) || Hash(input)!=hashes[keys[i]])throw new InvalidDataException(keys[i]+" failed verification. Download the installer again.");
                    input.Position=0;Extract(input,stage,prefixes[i],false);
                }
                if(i==0)ValidateApp(stage,Manifest(stage));
            }
            if(!File.Exists(Path.Combine(stage,"tools","sceneflow-base","python.exe")) ||
               !File.Exists(Path.Combine(stage,"tools","ffmpeg","portable","sceneflow-windows","bin","ffmpeg.exe")) ||
               !File.Exists(Path.Combine(stage,"tools","ffmpeg","portable","sceneflow-windows","bin","ffprobe.exe")))
                throw new InvalidDataException("Private runtime or video export tools are missing.");
            // An empty user-created folder may be used. Do not remove anything it contains.
            if(Directory.Exists(root))Directory.Delete(root,false);
            Directory.Move(stage,root);
            Log("Installed verified application and private runtime in "+root);
        }finally{
            if(Directory.Exists(stage) && String.Equals(Path.GetDirectoryName(stage),parent,StringComparison.OrdinalIgnoreCase) &&
                Path.GetFileName(stage).StartsWith(".sceneflow-install-",StringComparison.Ordinal))Directory.Delete(stage,true);
        }
    }
}

