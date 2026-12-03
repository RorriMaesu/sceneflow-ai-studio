using System;
using System.IO;
using System.IO.Compression;
using System.Net;
using System.Net.Sockets;
using System.Security.Cryptography;
using System.Diagnostics;
using System.Collections.Generic;
using System.Linq;
using System.Text;
using System.Threading;
using System.Windows.Forms;
using System.Web.Script.Serialization;

partial class SceneFlowSetup {
    static readonly JavaScriptSerializer Json = new JavaScriptSerializer();
    static readonly string BaseFolder = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
    static string root, runtimeRoot, explicitPort, requestedPort;
    static bool browserUnavailable;
    static string shortcutName;
    static bool headless, approved, noLaunch, noShortcut, offline, setupOnly, stop, noBrowser, open;
    internal static Action<string,int> Progress = delegate(string message,int percent) { Console.WriteLine(message); };
    static string At(params string[] parts) { return parts.Aggregate(root, Path.Combine); }
    static bool Has(string[] args, string key) {return Array.IndexOf(args,key)>=0;}
    static string Option(string[] args,string key) {
        int i=Array.IndexOf(args,key); if(i<0)return null;
        if(i+1>=args.Length || args[i+1].StartsWith("--"))throw new ArgumentException("Supply a value for "+key+".");
        return args[i+1];
    }
    internal static string LogPath { get { return Path.Combine(root,"logs","beginner-setup.log"); } }
    static void Log(string message) {
        Directory.CreateDirectory(At("logs"));
        File.AppendAllText(LogPath, DateTime.Now.ToString("s")+"  "+message+Environment.NewLine, new UTF8Encoding(false));
    }
    static string Quote(string path) {return "\""+path.Replace("\"","\\\"")+"\"";}
    static string Hash(Stream input) {
        using(var sha=SHA256.Create())return BitConverter.ToString(sha.ComputeHash(input)).Replace("-","").ToLowerInvariant();
    }
    static bool Valid(string file,long size,string hash) {
        if(!File.Exists(file)||new FileInfo(file).Length!=size)return false;
        using(var stream=File.OpenRead(file))return Hash(stream)==hash;
    }
    static Dictionary<string,object> ReadJson(string path) {
        if(!File.Exists(path))return new Dictionary<string,object>();
        try { return Json.Deserialize<Dictionary<string,object>>(File.ReadAllText(path)) ?? new Dictionary<string,object>(); }
        catch(Exception e) {
            if(!(e is ArgumentException) && !(e is InvalidOperationException))throw;
            throw new InvalidDataException("Studio could not read the saved settings in "+path+". Install in a separate folder to open a new Studio, or restore your saved settings from a backup.",e);
        }
    }
    static string Value(Dictionary<string,object> values,string key) {
        object v;return values.TryGetValue(key,out v) ? Convert.ToString(v):"";
    }
    static void SaveJson(string path, Dictionary<string,object> values) {
        string text=Json.Serialize(values);
        if(File.Exists(path) && File.ReadAllText(path)==text)return;
        Directory.CreateDirectory(Path.GetDirectoryName(path));
        string temp=path+"."+Guid.NewGuid().ToString("N")+".tmp";
        File.WriteAllText(temp,text,new UTF8Encoding(false));
        try {if(File.Exists(path))File.Replace(temp,path,null);else File.Move(temp,path);}
        finally {if(File.Exists(temp))File.Delete(temp);}
    }
    static int Run(string exe,string arguments,int seconds) {
        var info=new ProcessStartInfo(exe,arguments){WorkingDirectory=root,UseShellExecute=false,CreateNoWindow=true,RedirectStandardInput=true,RedirectStandardOutput=true,RedirectStandardError=true};
        Directory.CreateDirectory(At("temp")); Directory.CreateDirectory(At("cache"));
        foreach(string key in new[]{"TEMP","TMP","TMPDIR"})info.EnvironmentVariables[key]=At("temp");
        info.EnvironmentVariables["STUDIO_ROOT"]=root;
        if(!String.IsNullOrEmpty(explicitPort))info.EnvironmentVariables["STUDIO_PORT"]=explicitPort;
        info.EnvironmentVariables["PYTHONDONTWRITEBYTECODE"]="1";
        info.EnvironmentVariables["PYTHONIOENCODING"]="utf-8";
        info.EnvironmentVariables["UV_CACHE_DIR"]=At("cache","uv");
        info.EnvironmentVariables["UV_PYTHON_INSTALL_DIR"]=At("tools","python");
        info.EnvironmentVariables["UV_PYTHON_BIN_DIR"]=At("tools","python-bin");
        info.EnvironmentVariables["UV_PYTHON_INSTALL_REGISTRY"]="false";
        info.EnvironmentVariables["PIP_CACHE_DIR"]=At("cache","pip");
        Directory.CreateDirectory(At("logs"));
        using(var writer=new StreamWriter(LogPath,true))using(var process=new Process()) {
            process.StartInfo=info;
            DataReceivedEventHandler capture=delegate(object s, DataReceivedEventArgs e){if(e.Data!=null)lock(writer)writer.WriteLine(e.Data);};
            process.OutputDataReceived+=capture;process.ErrorDataReceived+=capture;
            process.Start();process.StandardInput.Close();process.BeginOutputReadLine();process.BeginErrorReadLine();
            if(!process.WaitForExit(seconds*1000)){process.Kill();throw new TimeoutException(Path.GetFileName(exe)+" timed out. Details are in "+LogPath);}
            process.WaitForExit();return process.ExitCode;
        }
    }
    static bool Works(string python) {
        return File.Exists(python) && Run(python,"-B -I -c \"import sys,fastapi,uvicorn,PIL,psutil,httpx,websockets,multipart,pydantic,pynvml; assert sys.version_info >= (3,11) and pydantic.__version__.split('.')[0]=='2'\"",35)==0;
    }
    static string FindPython(string folder) {
        if(String.IsNullOrWhiteSpace(folder))return null;
        foreach(string rel in new[]{@"tools\sceneflow-base\python.exe",@".venv\Scripts\python.exe"}) {
            string path=Path.Combine(folder,rel);if(Works(path))return path;
        }
        return null;
    }
    static string FindMedia(string folder) {
        if(String.IsNullOrEmpty(folder))return null;
        var area=Path.Combine(folder,"tools","ffmpeg");
        if(!Directory.Exists(area))return null;
        foreach(var exe in Directory.GetFiles(area,"ffmpeg.exe",SearchOption.AllDirectories)) {
            if(File.Exists(Path.Combine(Path.GetDirectoryName(exe),"ffprobe.exe")))return exe;
        }
        return null;
    }
    static string Fetch(string url,string name,long bytes,string expected) {
        var path=At("cache","bootstrap",name);
        Directory.CreateDirectory(Path.GetDirectoryName(path));
        if(Valid(path,bytes,expected))return path;
        if(offline)throw new IOException("Offline setup needs "+name+". Use the full SceneFlow-Setup.exe for a fresh offline installation.");
        string temp=path+".part";
        var request=(HttpWebRequest)WebRequest.Create(url);request.Timeout=120000;request.ReadWriteTimeout=120000;request.UserAgent="SceneFlow-Setup";
        using(var response=request.GetResponse())using(var input=response.GetResponseStream())using(var output=File.Create(temp)) {
            var buffer=new byte[1024*1024];long size=0;int n;
            while((n=input.Read(buffer,0,buffer.Length))>0){size+=n;if(size>bytes)throw new InvalidDataException(name+" is larger than the verified release.");output.Write(buffer,0,n);}
        }
        if(!Valid(temp,bytes,expected))throw new InvalidDataException(name+" failed its checksum. Click Retry to download it again.");
        if(File.Exists(path))File.Delete(path);File.Move(temp,path);return path;
    }
    static string PrivatePython() {
        Progress("Installing private Python and Studio packages",55);
        string archive=Fetch("https://github.com/astral-sh/uv/releases/download/0.10.0/uv-x86_64-pc-windows-msvc.zip","uv-0.10.0.zip",21758991,"4037b444541f695cd2eb93188a9346de3e334af562381411deade0a31c7bf898");
        using(var input=File.OpenRead(archive))Extract(input,At("tools","uv"),"",true);
        string uv=Directory.GetFiles(At("tools","uv"),"uv.exe",SearchOption.AllDirectories).Single();
        if(Run(uv,"-qq python install 3.12.12 --no-bin --no-registry --install-dir "+Quote(At("tools","python")),1200)!=0)
            throw new IOException("Private Python could not finish. Check your connection and retry.");
        string basePython=At("tools","python","cpython-3.12.12-windows-x86_64-none","python.exe");
        string python=At(".venv","Scripts","python.exe");
        if(!File.Exists(python)&&Run(uv,"-qq venv --python "+Quote(basePython)+" "+Quote(At(".venv")),180)!=0)
            throw new IOException("Could not create the private Python environment.");
        if(Run(uv,"-qq pip sync --python "+Quote(python)+" --require-hashes --link-mode copy "+Quote(At("backend","bootstrap-lock.txt")),1200)!=0 || !Works(python))
            throw new IOException("Could not install Studio's verified packages. Check your connection and retry.");
        return python;
    }
    static string MediaTools() {
        Progress("Installing the video export tools",68);
        string archive=Fetch("https://github.com/GyanD/codexffmpeg/releases/download/9.0.2/ffmpeg-9.0.2-essentials_build.zip","ffmpeg-9.0.2.zip",114768076,"60f467265b1e312373dbcd92200c2618a74850f98d3d078e94296bb3fa2047ba");
        using(var input=File.OpenRead(archive))Extract(input,At("tools","ffmpeg","portable"),"",true);
        string found=FindMedia(root);if(found==null)throw new IOException("The video export tools could not be installed.");return found;
    }
    static bool PortIsFree(int n) {
        var candidate=new TcpListener(IPAddress.Loopback,n);
        try {candidate.ExclusiveAddressUse=true;candidate.Start();return true;}
        catch(SocketException){return false;}
        finally {candidate.Stop();}
    }
    static bool ServesThisStudio(int port,bool checkVersion=false) {
        var req=(HttpWebRequest)WebRequest.Create("http://127.0.0.1:"+port+"/api/health");
        req.Proxy=null;req.AllowAutoRedirect=false;req.Timeout=1000;req.ReadWriteTimeout=1000;
        try {
            using(var response=req.GetResponse())using(var stream=response.GetResponseStream())using(var reader=new StreamReader(stream)) {
                var chars=new char[4097];int length=reader.ReadBlock(chars,0,chars.Length);
                if(length==0 || length>=chars.Length)return false;
                var info=Json.Deserialize<Dictionary<string,object>>(new string(chars,0,length));
                using(var memory=new MemoryStream(Encoding.UTF8.GetBytes(root.ToLowerInvariant())))
                    return info!=null&&Value(info,"service")=="SceneFlow Studio Agent"&&Value(info,"workspace_key")==Hash(memory).Substring(0,24) &&
                        (!checkVersion || Source.GetName().Version.Major+Source.GetName().Version.Minor==0 || Value(info,"version")==Source.GetName().Version.ToString(3));
            }
        } catch(WebException){return false;}catch(IOException){return false;}catch(ArgumentException){return false;}catch(InvalidOperationException){return false;}
    }
    static int RunningPort(bool wait) {
        string endpoint=At("config","agent-endpoint.json");
        for(int attempt=0;attempt<(wait?20:1);attempt++) {
            if(!File.Exists(endpoint))return 0;
            int port;
            try {if(!Int32.TryParse(Value(ReadJson(endpoint),"port"),out port)||port<1024||port>65535)return 0;}
            catch(InvalidDataException){return 0;}
            if(PortIsFree(port))return 0;
            if(ServesThisStudio(port))return port;
            if(wait)Thread.Sleep(500);
        }
        return 0;
    }
    static string ChoosePort(string previous) {
        string port=requestedPort ?? Environment.GetEnvironmentVariable("STUDIO_PORT");
        if(!String.IsNullOrEmpty(port)) {
            int n;if(!Int32.TryParse(port,out n)||n<1024||n>65535)throw new ArgumentException("Choose a port from 1024 to 65535.");
            return n.ToString();
        }
        int running=RunningPort(false);if(running!=0)return running.ToString();
        int saved;
        if(Int32.TryParse(previous,out saved)&&saved>=1024&&saved<=65535&&(stop||PortIsFree(saved)||ServesThisStudio(saved)))return saved.ToString();
        foreach(int n in Enumerable.Range(8770,30))if(PortIsFree(n))return n.ToString();
        throw new IOException("Studio could not find an available local connection. Close an unused Studio window and its launcher, then try again.");
    }
    static void Shortcut() {
        if(noShortcut)return;
        ShortcutIn(Environment.GetFolderPath(Environment.SpecialFolder.Programs));
    }
    static void ShortcutIn(string menu) {
        if(String.IsNullOrEmpty(menu))return;
        object shell=null, item=null;
        try {
            Type t=Type.GetTypeFromProgID("WScript.Shell"); shell=Activator.CreateInstance(t);
            string title="SceneFlow Studio";
            for(int i=0;;i++) {
                if(i>0)title="SceneFlow Studio "+Source.GetName().Version.ToString(3)+(i==1?"":" ("+i+")");
                string link=Path.Combine(menu,title+".lnk");
                item=t.InvokeMember("CreateShortcut",System.Reflection.BindingFlags.InvokeMethod,null,shell,new object[]{link});
                if(!File.Exists(link))break;
                string previous=Convert.ToString(item.GetType().InvokeMember("TargetPath",System.Reflection.BindingFlags.GetProperty,null,item,null));
                if(String.Equals(previous,At("SceneFlowSetup.exe"),StringComparison.OrdinalIgnoreCase))break;
                System.Runtime.InteropServices.Marshal.ReleaseComObject(item);item=null;
            }
            Type type=item.GetType();
            type.InvokeMember("TargetPath",System.Reflection.BindingFlags.SetProperty,null,item,new object[]{At("SceneFlowSetup.exe")});
            type.InvokeMember("Arguments",System.Reflection.BindingFlags.SetProperty,null,item,new object[]{"--open"});
            type.InvokeMember("WorkingDirectory",System.Reflection.BindingFlags.SetProperty,null,item,new object[]{root});
            type.InvokeMember("Save",System.Reflection.BindingFlags.InvokeMethod,null,item,null);shortcutName=title;
        } catch(Exception error) {Log("Start menu shortcut unavailable; use SceneFlowSetup.exe in the installation folder. "+error.Message);}
        finally {if(item!=null)System.Runtime.InteropServices.Marshal.ReleaseComObject(item);if(shell!=null)System.Runtime.InteropServices.Marshal.ReleaseComObject(shell);}
    }
    static void EnsureStudio() {
        string statePath=At("local","windows-setup.json");
        bool firstInstall=HasPayload&&!File.Exists(statePath);
        Dictionary<string,object> state;
        try {state=ReadJson(statePath);}catch(InvalidDataException) {
            File.Copy(statePath,statePath+"."+Guid.NewGuid().ToString("N")+".bak");
            state=new Dictionary<string,object>();
        }
        explicitPort=stop||noLaunch||setupOnly?ChoosePort(Value(state,"port")):null;
        string existing=Value(state,"python");
        if(stop){
            string exe=File.Exists(existing)?existing:FindPython(root);
            if(exe==null || Run(exe,"-B "+Quote(At("backend","launch.py"))+" --stop",35)!=0)throw new IOException("Could not stop this Studio. See "+LogPath);
            return;
        }
        // Reopening only needs to recover a pending app update and run the user's selected installation.
        if(open && !setupOnly && !noLaunch && File.Exists(existing) && File.Exists(Value(state,"ffmpeg")) && File.Exists(Value(state,"ffprobe"))) {
            Launch(existing);return;
        }
        if(!File.Exists(At("frontend","dist","index.html")) || !File.Exists(At("backend","bootstrap-lock.txt")))
            throw new IOException("This folder is missing the built app. Open the full SceneFlow-Setup.exe to install it.");
        Progress("Checking the Studio program",65);
        string python=FindPython(root);
        if(python==null && !String.IsNullOrEmpty(runtimeRoot))python=FindPython(runtimeRoot);
        if(python==null && Works(existing))python=existing;
        if(python==null && !HasPayload)python=FindPython(@"M:\AI-Video-Studio");
        string media=FindMedia(root) ?? FindMedia(runtimeRoot);
        if(media==null && File.Exists(Value(state,"ffmpeg")) && File.Exists(Value(state,"ffprobe")))media=Value(state,"ffmpeg");
        if(media==null && !HasPayload)media=FindMedia(@"M:\AI-Video-Studio");
        if((python==null||media==null)&&!approved&&!HasPayload)
            throw new InvalidOperationException("The private runtime needs setup. Open the full SceneFlow-Setup.exe, or run SETUP_STUDIO.bat to review private tool downloads.");
        if(HasPayload && (python==null || media==null))
            throw new IOException("The included tools could not start. Check the setup log and choose a fresh installation folder to reinstall the offline runtime.");
        if(python==null)python=PrivatePython();
        if(media==null)media=MediaTools();
        string probe=Path.Combine(Path.GetDirectoryName(media),"ffprobe.exe");
        Progress("Checking video export and saving this installation",82);
        if(Run(media,"-version",15)!=0 || Run(probe,"-version",15)!=0)throw new IOException("FFmpeg or FFprobe could not start on this PC.");
        string prefs=At("config","settings.json");var settings=ReadJson(prefs);
        bool newSettings=!File.Exists(prefs);
        bool changed=false;
        if(!File.Exists(Value(settings,"ffmpeg"))){settings["ffmpeg"]=media;changed=true;}
        if(!File.Exists(Value(settings,"ffprobe"))){settings["ffprobe"]=probe;changed=true;}
        if(newSettings){settings["auto_start_comfy"]=false;settings["auto_start_ollama"]=false;changed=true;}
        if(changed)SaveJson(prefs,settings);
        if(firstInstall) {
            Progress("Preparing folders for your first film",88);
            if(Run(python,"-B "+Quote(At("backend","launch.py"))+" --prepare-workspace",45)!=0)
                throw new IOException("Studio could not prepare storage here. Check that this drive has space and that you can save a file in this folder, then retry.");
        }
        state["python"]=python;state["ffmpeg"]=media;state["ffprobe"]=probe;
        if(noLaunch||setupOnly)state["port"]=explicitPort;
        SaveJson(statePath,state);
        if(HasPayload) {
            string launchFile=At("Open SceneFlow.cmd");
            if(!File.Exists(launchFile))File.WriteAllText(launchFile,"@echo off\r\nstart \"\" \"%~dp0SceneFlowSetup.exe\" --open %*\r\n",Encoding.ASCII);
            Shortcut();
        }
        if(!setupOnly&&!noLaunch)Launch(python);
        Progress(noLaunch||setupOnly?"Setup complete":"Your studio is open",100);
    }
    // Windows maps a running .exe. Give the old updater an unmapped copy at the
    // installed path so even a partially restored 0.24 updater can replace it.
    static void RecoverBeforeOpen(string python) {
        string journal=At("local","app-update.json");
        if(!File.Exists(journal))return;
        var plan=ReadJson(journal);
        if(!String.Equals(Value(plan,"root"),root,StringComparison.OrdinalIgnoreCase))
            throw new IOException("This update belongs to a different Studio folder.");
        string state=Value(plan,"state");
        if(state!="scheduled" && state!="applying" && state!="checking" &&
           state!="rolling_back" && state!="rollback_scheduled")return;
        string helper=At("SceneFlowSetup.exe");
        if(state!="scheduled" && String.Equals(Source.Location,helper,StringComparison.OrdinalIgnoreCase)) {
            string temp=At("temp");
            RejectLinks(temp);
            Directory.CreateDirectory(temp);
            string unique=Guid.NewGuid().ToString("N");
            string copy=Path.Combine(temp,"recovery-copy-"+unique+".tmp");
            string mapped=Path.Combine(temp,"recovery-host-"+unique+".tmp");
            try {
                File.Copy(helper,copy);
                File.Replace(copy,helper,mapped);
            } finally {if(File.Exists(copy))File.Delete(copy);}
        }
        if(Run(python,"-B "+Quote(At("backend","apply_update.py"))+" --root "+Quote(root)+" --recover",120)!=0)
            throw new IOException("The previous application update needs attention. See "+LogPath);
    }
    static string Launch(string python,bool copyLink=false) {
        Progress("Opening your local Studio",94);
        RecoverBeforeOpen(python);
        // Serialize endpoint selection through the actual health handshake, including parallel installations.
        string user;using(var identity=System.Security.Principal.WindowsIdentity.GetCurrent())user=identity.User.Value;
        using(var guard=new Mutex(false,"Local\\SceneFlowStudioStart-"+user)) {
            bool acquired=false;
            try {
                try {acquired=guard.WaitOne(0);}
                catch(AbandonedMutexException){acquired=true;}
                if(!acquired) {
                    Progress("Waiting for another Studio window to finish opening",93);
                    try {acquired=guard.WaitOne(TimeSpan.FromMinutes(3));}
                    catch(AbandonedMutexException){acquired=true;}
                }
                if(!acquired)throw new IOException("Another Studio is taking a while to open. Wait a moment, then try again.");
                return OpenLocalConnection(python,copyLink);
            } finally {if(acquired)guard.ReleaseMutex();}
        }
    }
    static string OpenLocalConnection(string python,bool copyLink) {
        string statePath=At("local","windows-setup.json");
        var state=ReadJson(statePath);
        bool automatic=String.IsNullOrEmpty(requestedPort??Environment.GetEnvironmentVariable("STUDIO_PORT"));
        bool skipOptional=false;
        string arguments="-B "+Quote(At("backend","launch.py"))+" --quiet"+(noBrowser||copyLink?" --no-browser":"");
        for(int attempt=0;attempt<3;attempt++) {
            explicitPort=ChoosePort(Value(state,"port"));
            int port=Int32.Parse(explicitPort);
            if(copyLink && ServesThisStudio(port,true)) {
                string link=CurrentLink(port);
                if(link==null) {
                    if(Run(python,"-B "+Quote(At("backend","launch.py"))+" --issue-pair-code --quiet",15)!=0)
                        throw new IOException("Studio could not renew the sign-in link. Select Open Studio again and retry.");
                    link=CurrentLink(port);
                }
                if(link==null)throw new IOException("The sign-in link is unavailable. Select Open Studio again and retry.");
                state["port"]=explicitPort;SaveJson(statePath,state);
                return link;
            }
            int code=Run(python,arguments+(skipOptional?" --skip-optional-start":""),100);
            if(code==0||code==3) {
                state["port"]=explicitPort;SaveJson(statePath,state);browserUnavailable=code==3;
                if(!copyLink)return null;
                string link=CurrentLink(port);
                if(!ServesThisStudio(port)||link==null)
                    throw new IOException("Studio could not confirm the address for this installation. Select Open Studio again.");
                return link;
            }
            if(code==5 && automatic && RunningPort(true)!=0)continue;
            if(code!=4 && (PortIsFree(port)||ServesThisStudio(port)))break;
            if(!automatic)throw new IOException("Another program is using the requested port "+port+". Open Studio without a port setting or choose an available port.");
            if(code!=4)skipOptional=true;
            Progress("Another program took that connection. Trying a different one",94);
        }
        throw new IOException("Studio could not start its local program. Try opening it again. The setup log contains the details.");
    }
    static string CurrentLink(int port) {
        var data=ReadJson(At("config","agent.json"));
        string code=Value(data,"pair_code");
        object expires;double deadline;
        if(String.IsNullOrEmpty(code)||!data.TryGetValue("pair_expires",out expires) ||
            !Double.TryParse(Convert.ToString(expires,System.Globalization.CultureInfo.InvariantCulture),System.Globalization.NumberStyles.Float,
                System.Globalization.CultureInfo.InvariantCulture,out deadline))return null;
        if(deadline<(DateTime.UtcNow-new DateTime(1970,1,1,0,0,0,DateTimeKind.Utc)).TotalSeconds+595)return null;
        return "http://127.0.0.1:"+port+"/#pair="+Uri.EscapeDataString(code);
    }
    static string FreshSignInLink() {
        string python=Value(ReadJson(At("local","windows-setup.json")),"python");
        if(!File.Exists(python))throw new IOException("Studio could not create the link. Select Open Studio again and retry.");
        return Launch(python,true);
    }
    internal static void Install(string destination, bool shortcut) {
        root=Path.GetFullPath(destination).TrimEnd('\\');
        if(root.Length<4 || String.Equals(Path.GetPathRoot(root).TrimEnd('\\'),root,StringComparison.OrdinalIgnoreCase))throw new IOException("Choose a dedicated folder inside the drive.");
        if(!Environment.Is64BitOperatingSystem)throw new PlatformNotSupportedException("SceneFlow requires 64-bit Windows.");
        // A mutex avoids replacing a partial setup when the installer is opened twice.
        string key;using(var mem=new MemoryStream(Encoding.UTF8.GetBytes(root.ToUpperInvariant())))key=Hash(mem).Substring(0,24);
        using(var mutex=new Mutex(false,"Local\\SceneFlowSetup-"+key)) {
            bool acquired=false;
            try {
                try{acquired=mutex.WaitOne(0);}catch(AbandonedMutexException){acquired=true;}
                if(!acquired)throw new IOException("Another setup is already working in this folder. Wait for it to finish.");
                if(HasPayload)InstallPayload();
                noShortcut=!shortcut;
                EnsureStudio();
            } finally {if(acquired)mutex.ReleaseMutex();}
        }
    }
    [STAThread] static int Main(string[] args) {
        try {
            headless=Has(args,"--headless");approved=Has(args,"--approved"); noLaunch=Has(args,"--no-launch"); noBrowser=Has(args,"--no-browser");
            setupOnly=Has(args,"--setup-only");stop=Has(args,"--stop");offline=Has(args,"--offline"); noShortcut=Has(args,"--no-shortcut");
            open=Has(args,"--open")||(!HasPayload&&!headless&&!setupOnly&&!noLaunch&&!stop);
            if(headless&&!HasPayload&&!open&&!stop)setupOnly=true;
            runtimeRoot=Option(args,"--runtime-root");requestedPort=Option(args,"--port");
            root=Option(args,"--install-dir")??(HasPayload?DefaultDestination():BaseFolder);
            if(Has(args,"--help")){
                Console.WriteLine("SceneFlow-Setup.exe [--install-dir FOLDER] [--headless --approved] [--no-launch | --no-browser] [--offline] [--no-shortcut] [--port PORT] [--runtime-root OTHER_STUDIO]");
                return 0;
            }
            if(!HasPayload&&!Path.GetFullPath(root).TrimEnd('\\').Equals(BaseFolder,StringComparison.OrdinalIgnoreCase))
                throw new IOException("Use the full SceneFlow-Setup.exe to install into a new folder.");
            ServicePointManager.SecurityProtocol=SecurityProtocolType.Tls12;
            if(headless||stop) {
                if(HasPayload&&!approved)throw new ArgumentException("Unattended installation requires --approved.");
                Install(root,!noShortcut);return browserUnavailable?3:0;
            }
            Application.EnableVisualStyles();Application.SetCompatibleTextRenderingDefault(false);
            return SetupForm.ShowSetup(root,HasPayload,open,setupOnly,!noShortcut);
        }catch(Exception error){
            Console.Error.WriteLine(error.Message);
            if(!headless)MessageBox.Show(error.Message,"SceneFlow setup",MessageBoxButtons.OK,MessageBoxIcon.Warning);
            return 1;
        }
    }
}

