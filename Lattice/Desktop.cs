using System;
using System.IO;
using System.Drawing;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using System.Diagnostics;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;
using System.Runtime.InteropServices;

sealed class Desktop : Form {
    static string dir = AppDomain.CurrentDomain.BaseDirectory;
    static bool probe;
    static string home;
    Process child;
    WebView2 view = new WebView2();
    string firstLine;
    bool quit = false;

    [DllImport("user32.dll")] static extern bool SetProcessDPIAware();

    [STAThread]
    static int Main(string[] args) {
        probe = args.Length == 2 && args[0] == "--smoke-test";
        home = probe ? Path.GetFullPath(args[1]) : Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"LatticeDesk");
        Directory.CreateDirectory(home);
        SetProcessDPIAware();
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        bool unique;
        using(var guard = new Mutex(true,probe ? "Local\\LatticeProbe" : "Local\\LatticeDesktop",out unique)){
            if (!unique) {
                if (!probe) MessageBox.Show("Lattice 已在运行，请从任务栏切换到已有窗口。","Lattice");
                return 1;
            }
            Application.Run(new Desktop());
        }
        return Environment.ExitCode;
    }

    Desktop() {
        Text="Lattice   ·   智能工作台";
        Icon=Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        StartPosition = FormStartPosition.CenterScreen;
        Size s = Screen.PrimaryScreen.WorkingArea.Size;
        Size = new Size(Math.Min(1390, s.Width - 52),Math.Min(910, s.Height - 60));
        MinimumSize = new Size(970, 650);
        BackColor = Color.White;
        if(probe) { ShowInTaskbar=false; Opacity=0; }
        view.Dock=DockStyle.Fill;
        Controls.Add(view);
        Shown += async delegate { await Start(); };
        FormClosing += delegate(object sender,FormClosingEventArgs e) {
            if(!probe && !quit && Text.Contains("运行中") && MessageBox.Show(
                "关闭窗口会停止当前任务，仍要退出吗？","Lattice",MessageBoxButtons.YesNo)!=DialogResult.Yes) e.Cancel=true;
        };
        FormClosed += delegate {
            quit = true;
            if(child!=null) {
                try {
                    child.StandardInput.Close();
                    if(!child.WaitForExit(2500)) child.Kill();
                } catch {}
                child.Dispose();
            }
        };
    }
    void Failed(string message) {
        Environment.ExitCode=2;
        if(probe) File.WriteAllText(Path.Combine(home,"probe.txt"),message);
        else MessageBox.Show(message,"Lattice 启动失败",MessageBoxButtons.OK,MessageBoxIcon.Warning);
        Close();
    }
    async Task Start(){
        try{
            string exe = Path.Combine(dir,"runtime","python.exe");
            var psi=new ProcessStartInfo(exe,"-B -X utf8 -u app.py --desktop --data \""+home+"\"");
            psi.WorkingDirectory=Path.Combine(dir,"app");
            psi.RedirectStandardInput=psi.RedirectStandardOutput=psi.RedirectStandardError=true;
            psi.UseShellExecute=false;
            psi.CreateNoWindow=true;
            child=Process.Start(psi);
            string err="";
            child.ErrorDataReceived+=delegate(object o,DataReceivedEventArgs e){ if(err.Length<1300) err+=e.Data+"\n"; };
            child.BeginErrorReadLine();
            var read=child.StandardOutput.ReadLineAsync();
            if(await Task.WhenAny(read,Task.Delay(30000))!=read) throw new Exception("本地服务启动超时。");
            firstLine=await read;
            if(firstLine==null || !firstLine.StartsWith("http://127.0.0.1:")) throw new Exception("本地服务未就绪。\n"+err);
            string origin=new Uri(firstLine).GetLeftPart(UriPartial.Authority)+"/";
            var env=await CoreWebView2Environment.CreateAsync(null, Path.Combine(home,"WebView"));
            await view.EnsureCoreWebView2Async(env);
            var core=view.CoreWebView2;
            core.Settings.AreDevToolsEnabled=false;
            core.Settings.IsStatusBarEnabled=false;
            core.Settings.IsPasswordAutosaveEnabled=false;
            core.Settings.IsGeneralAutofillEnabled=false;
            core.Settings.AreHostObjectsAllowed=false;
            core.NavigationStarting+=delegate(object s,CoreWebView2NavigationStartingEventArgs e){
                if(!e.Uri.StartsWith(origin,StringComparison.Ordinal)) e.Cancel=true;
            };
            core.NewWindowRequested+=delegate(object s,CoreWebView2NewWindowRequestedEventArgs e){ e.Handled=true; };
            core.PermissionRequested+=delegate(object s,CoreWebView2PermissionRequestedEventArgs e){ e.State=CoreWebView2PermissionState.Deny; };
            core.WebMessageReceived+=delegate(object s,CoreWebView2WebMessageReceivedEventArgs e){
                if(!e.Source.StartsWith(origin,StringComparison.Ordinal)) return;
                string msg=e.TryGetWebMessageAsString();
                if(msg=="busy" || msg=="idle") Text="Lattice   ·   智能工作台"+(msg=="busy" ? "   ·   运行中" : "");
                if(msg=="folder") using(var picker=new FolderBrowserDialog()){
                    picker.Description="选择当前会话的项目目录";
                    picker.ShowNewFolderButton=false;
                    if(picker.ShowDialog(this)==DialogResult.OK) core.PostWebMessageAsString(picker.SelectedPath);
                }
            };
            core.Navigate(firstLine);
            if(probe) {
                for(int i=0;i<100;i++){
                    await Task.Delay(250);
                    if(quit) return;
                    var loaded=await core.ExecuteScriptAsync("document.body && document.body.dataset.ready==='true'");
                    if (loaded=="true") {
                        File.WriteAllText(Path.Combine(home,"probe.txt"),"PASS "+await core.ExecuteScriptAsync("document.title + ' ' + document.querySelector('#main').innerText.slice(0,120)"));
                        Close();
                        return;
                    }
                }
                Failed("界面加载超时。"+await core.ExecuteScriptAsync("document.body.innerText.slice(0,400)"));
            }
        }catch(Exception ex){ if(!quit) Failed(ex.Message); }
    }
}
