using System;
using System.Drawing;
using System.IO;
using System.Threading.Tasks;
using System.Windows.Forms;

partial class SceneFlowSetup {
    sealed class SetupForm : Form {
        readonly bool packaged, autoOpen, setupOnlyScreen;
        readonly TextBox folder;
        readonly Button browse, go, close, reopen, copyLink;
        readonly CheckBox shortcut;
        readonly Label title, detail, folderLabel, destination, status;
        readonly ProgressBar progress;
        readonly LinkLabel showLog, showFolder;
        readonly ToolTip tips=new ToolTip();
        bool working, completed;
        int result=2;
        Destination selection;
        static readonly Color Ink=Color.FromArgb(28,32,46), Quiet=Color.FromArgb(72,78,95), Blue=Color.FromArgb(67,56,145), ErrorInk=Color.FromArgb(143,51,37);

        static Label TextLine(string text,int size,FontStyle weight,int y,int height) {
            return new Label{Text=text,AutoSize=false,Bounds=new Rectangle(26,y,540,height),ForeColor=weight==FontStyle.Bold?Ink:Quiet,
                Font=new Font("Segoe UI",size,weight),BackColor=Color.Transparent,TextAlign=ContentAlignment.MiddleLeft,UseMnemonic=false};
        }
        static Button ActionButton(string name,string text,int x,int y,int width) {
            return new Button{Name=name,Text=text,Bounds=new Rectangle(x,y,width,38),UseVisualStyleBackColor=true};
        }
        SetupForm(string path,bool payload,bool reopenOnStart,bool only,bool makeShortcut) {
            packaged=payload;setupOnlyScreen=only;
            autoOpen=!payload&&reopenOnStart&&File.Exists(Path.Combine(path,"local","windows-setup.json"));
            AutoScaleDimensions=new SizeF(96,96);AutoScaleMode=AutoScaleMode.Dpi;AutoScroll=true;
            Text="SceneFlow Studio";ClientSize=new Size(592,473);StartPosition=FormStartPosition.CenterScreen;
            var appIcon=Icon.ExtractAssociatedIcon(Application.ExecutablePath);if(appIcon!=null)Icon=appIcon;
            FormBorderStyle=FormBorderStyle.FixedDialog;MaximizeBox=false;BackColor=Color.FromArgb(249,250,253);
            Font=new Font("Segoe UI",10);ForeColor=Ink;
            var accent=new Panel{BackColor=Blue,Bounds=new Rectangle(0,0,592,5)};
            title=TextLine(autoOpen?"Opening SceneFlow Studio":payload?"Install SceneFlow Studio":"Set up SceneFlow Studio",21,FontStyle.Bold,20,44);
            detail=TextLine(payload?"Make your first film with the included tutorial. Choose where to keep Studio and your work. Setup needs 750 MB of free space.":
                autoOpen?"Opening your saved projects in a browser on this PC.":"Set up this copy of Studio. Its programs and video tools can use up to 400 MB of downloads.",10,FontStyle.Regular,65,54);
            folderLabel=TextLine("Studio folder",10,FontStyle.Bold,125,26);
            folder=new TextBox{Text=path,Name="InstallFolder",AccessibleName="Studio folder",Bounds=new Rectangle(26,154,410,30),ReadOnly=!payload,TabIndex=0};
            browse=ActionButton("BrowseFolder","Browse…",445,149,121);browse.Enabled=payload;browse.TabIndex=1;
            browse.Click+=delegate {
                using(var picker=new FolderBrowserDialog{Description="Choose a folder or a drive for SceneFlow Studio",ShowNewFolderButton=true}) {
                    if(Directory.Exists(folder.Text))picker.SelectedPath=folder.Text;
                    if(picker.ShowDialog(this)==DialogResult.OK)folder.Text=picker.SelectedPath;
                }
            };
            destination=TextLine("",10,FontStyle.Bold,191,54);destination.Name="DestinationPreview";destination.AccessibleName="Actual Studio location";
            shortcut=new CheckBox{Text="Add a shortcut to my Start menu",Checked=makeShortcut,Visible=payload,AutoSize=true,Location=new Point(26,252),TabIndex=2};
            status=TextLine("",10,FontStyle.Regular,295,65);status.Name="SetupStatus";status.AccessibleName="Setup status";
            progress=new ProgressBar{Bounds=new Rectangle(26,366,540,8),Visible=false,AccessibleName="Installation progress"};
            showLog=new LinkLabel{Text="Open setup log",AutoSize=true,Location=new Point(26,383),Visible=false,TabIndex=3};
            showLog.LinkClicked+=delegate {try{System.Diagnostics.Process.Start("notepad.exe",Quote(LogPath));}catch(Exception ex){ShowMessage(ex);}};
            showFolder=new LinkLabel{Name="ShowStudioFolder",Text="Open installation folder",AutoSize=true,Location=new Point(26,251),Visible=false,TabIndex=1};
            showFolder.LinkClicked+=delegate {try{System.Diagnostics.Process.Start(new System.Diagnostics.ProcessStartInfo(root){UseShellExecute=true});}catch(Exception ex){ShowMessage(ex);}};
            close=ActionButton("CancelSetup","Cancel",329,412,82);close.TabIndex=5;
            close.Click+=delegate {if(!working)Close();};
            go=ActionButton("InstallAndOpen","Install and open",417,412,149);go.TabIndex=4;go.BackColor=Blue;go.ForeColor=Color.White;go.UseVisualStyleBackColor=false;
            go.FlatStyle=FlatStyle.Flat;go.FlatAppearance.BorderSize=0;go.Font=new Font("Segoe UI",10,FontStyle.Bold);
            reopen=ActionButton("ReopenStudio","Open Studio again",26,412,158);reopen.Visible=false;reopen.TabIndex=2;
            copyLink=ActionButton("CopyStudioLink","Copy sign-in link",193,412,145);copyLink.Visible=false;copyLink.TabIndex=3;
            tips.SetToolTip(copyLink,"Create a private, one-use sign-in link for a browser on this computer.");
            Controls.AddRange(new Control[]{accent,title,detail,folderLabel,folder,browse,destination,shortcut,status,progress,showLog,showFolder,close,go,reopen,copyLink});
            AcceptButton=go;CancelButton=close;
            go.Click+=async delegate {await BeginSetup();};
            reopen.Click+=async delegate {await OpenAgain(false);};
            copyLink.Click+=async delegate {await OpenAgain(true);};
            folder.TextChanged+=delegate {if(!working&&!completed)RefreshDestination();};
            Shown+=async delegate {
                var area=Screen.FromControl(this).WorkingArea;
                if(Height>area.Height){Height=area.Height;Top=area.Top;}
                RefreshDestination();
                if(autoOpen)await BeginSetup();else if(go.Enabled)go.Focus();else folder.Focus();
            };
            FormClosing+=delegate(object s,FormClosingEventArgs e){if(working)e.Cancel=true;};
        }
        void ShowMessage(Exception e) {
            string message=e is UnauthorizedAccessException ?
                "Windows did not allow writing to that folder. Choose a folder you own, such as a folder on your project drive." : e.Message;
            status.Text=message;status.ForeColor=ErrorInk;status.AccessibleDescription=message;
            tips.SetToolTip(status,message);showLog.Visible=File.Exists(LogPath);
        }
        void DisplayPath(string label,string path) {
            string shown=path,first=Path.GetPathRoot(path);
            if(TextRenderer.MeasureText(path,destination.Font).Width>destination.ClientSize.Width) {
                string rest=path.Substring(first.Length);
                string prefix=first+"…\\";
                while(rest.Contains("\\") && TextRenderer.MeasureText(prefix+rest,destination.Font).Width>destination.ClientSize.Width)
                    rest=rest.Substring(rest.IndexOf('\\')+1);
                while(rest.Length>1 && TextRenderer.MeasureText(prefix+rest,destination.Font).Width>destination.ClientSize.Width)
                    rest=rest.Substring(1);
                shown=prefix+rest;
            }
            destination.Text=label.Length==0?shown:label+Environment.NewLine+shown;
            tips.SetToolTip(destination,path);destination.AccessibleDescription=path;
        }
        void RefreshDestination() {
            selection=null;status.ForeColor=Quiet;showLog.Visible=false;
            try {
                selection=packaged?PlanDestination(folder.Text):new Destination{Path=folder.Text,Installed=autoOpen,Note=autoOpen?"Returning to this Studio.":"Your files will stay in this Studio folder."};
                DisplayPath(selection.Installed?"Open from":"Save in",selection.Path);
                status.Text=selection.Note;status.AccessibleDescription=selection.Note;tips.SetToolTip(status,selection.Note);
                go.Text=setupOnlyScreen?"Set up":selection.Installed?"Open Studio":packaged?"Install and open":"Set up and open";
                go.Enabled=true;
            } catch(Exception error) {
                destination.Text="Choose another location to continue.";go.Enabled=false;ShowMessage(error);
            }
        }
        async Task BeginSetup() {
            if(working||completed)return;
            var preview=selection;
            RefreshDestination();if(selection==null){folder.Focus();return;}
            if(preview!=null && (!String.Equals(preview.Path,selection.Path,StringComparison.OrdinalIgnoreCase) || preview.Installed!=selection.Installed)) {
                status.Text="The contents of that folder changed. Check the location above, then select "+go.Text+" to continue.";
                status.AccessibleDescription=status.Text;return;
            }
            var plan=selection;bool wantShortcut=shortcut.Checked;
            working=true;go.Enabled=close.Enabled=browse.Enabled=folder.Enabled=shortcut.Enabled=false;
            progress.Value=0;progress.Visible=true;showLog.Visible=false;status.ForeColor=Ink;
            Progress=delegate(string msg,int percent) {if(!IsDisposed)Invoke((Action)delegate {status.Text=msg;progress.Value=percent;});};
            try {
                approved=true;
                await Task.Run(delegate {Install(plan.Path,wantShortcut);});
                working=false;result=0;
                ShowSuccess();
            } catch(Exception error) {
                working=false;result=1;progress.Visible=false;
                ShowMessage(error);go.Text="Try again";close.Text="Close";go.Enabled=close.Enabled=folder.Enabled=true;
                browse.Enabled=packaged;shortcut.Enabled=packaged;
            }
        }
        void ShowSuccess() {
            completed=true;
            title.Name="SetupSuccess";title.Text="Studio is ready";
            detail.Text=browserUnavailable?"Studio is running. Copy a sign-in link and paste it into a browser on this PC.":
                noLaunch||setupOnlyScreen?"Open Studio to start the guided tutorial. It runs in a browser on this PC.":
                autoOpen?"Your Studio opens in your browser. If you cannot find the tab, copy a sign-in link and paste it into a browser on this PC.":
                "Your Studio opens in your browser. Select Start tutorial to make your first film.";
            folderLabel.Text="Your Studio folder";destination.Top=152;DisplayPath("",root);
            folder.Visible=browse.Visible=go.Visible=progress.Visible=shortcut.Visible=showLog.Visible=false;
            showFolder.Visible=reopen.Visible=copyLink.Visible=true;
            status.ForeColor=Quiet;
            status.Text=shortcutName!=null?"Next time, open "+shortcutName+" from the Windows Start menu.":
                "Next time, double-click Open SceneFlow in the folder above. You can close this window.";
            if(browserUnavailable)status.Text+=" The sign-in link works once and expires in ten minutes.";
            close.Name="FinishSetup";close.Text="Done";close.Left=466;close.Enabled=true;close.Width=100;
            AcceptButton=close;close.Focus();
        }
        async Task OpenAgain(bool copy) {
            if(working)return;working=true;close.Enabled=reopen.Enabled=copyLink.Enabled=false;status.ForeColor=Ink;
            status.Text=copy?"Creating a one-use sign-in link…":"Opening Studio…";
            try {
                if(copy) {
                    string link=await Task.Run((Func<string>)FreshSignInLink);
                    Clipboard.SetText(link);
                    status.Text="Link copied. Paste it into a browser on this PC now. It signs in once.";
                } else {
                    string python=Value(ReadJson(At("local","windows-setup.json")),"python");
                    await Task.Run(delegate {Launch(python);});
                    status.Text=browserUnavailable?"Your browser did not open. Select Copy sign-in link, then paste it into your browser.":"Your Studio is ready in your browser.";
                }
            } catch(Exception error) {ShowMessage(error);}
            finally {working=false;close.Enabled=reopen.Enabled=copyLink.Enabled=true;}
        }
        public static int ShowSetup(string path,bool payload,bool reopen,bool only,bool makeShortcut) {
            using(var form=new SetupForm(path,payload,reopen,only,makeShortcut)){Application.Run(form);return form.result;}
        }
    }
}
