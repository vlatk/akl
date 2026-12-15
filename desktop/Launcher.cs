using System;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Management;
using System.Net;
using System.Reflection;
using System.Security.Cryptography;
using System.Diagnostics;
using System.Threading.Tasks;
using System.Windows.Forms;

class Launcher : Form {
    readonly string home=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"AKL","v0.2.0");
    const string asset="AKL-Portable-CPU.zip";
    readonly Label state=new Label(), gpu=new Label();
    readonly Button action=new Button();
    readonly CheckBox acceleration=new CheckBox();
    readonly ProgressBar progress=new ProgressBar();
    string backend="";
    bool busy;
    string Installed {get{return Path.Combine(home,"Any-Karaoke-Locally");}}
    string Host {get{return Path.Combine(Installed,"desktop","AKL.exe");}}
    [STAThread] static void Main(){
        Application.EnableVisualStyles(); Application.Run(new Launcher());
    }
    void Place(Control c,int x,int y,int w,int h,string text){
        c.SetBounds(x,y,w,h);c.Text=text;Controls.Add(c);
    }
    Launcher(){
        Text="AKL · Setup";Icon=Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        ClientSize=new Size(540,282);FormBorderStyle=FormBorderStyle.FixedDialog;MaximizeBox=false;
        StartPosition=FormStartPosition.CenterScreen;BackColor=Color.FromArgb(30,38,45);ForeColor=Color.WhiteSmoke;
        Font=new Font("Segoe UI",10);
        var title=new Label{Font=new Font("Segoe UI",24,FontStyle.Bold),ForeColor=Color.FromArgb(107,222,239)};
        Place(title,22,12,490,50,"AKL  /  KARAOKE");
        Place(gpu,24,76,490,44,"Checking display adapters…");
        Place(acceleration,24,119,490,25,"");acceleration.Visible=false;
        Place(state,24,157,490,43,"CPU playback and separation");
        Place(progress,24,202,490,9,"");
        Place(action,310,228,204,36,File.Exists(Host)?"Open AKL":"Install AKL");
        action.ForeColor=Color.Black;action.Click+=async(s,e)=>await Install();
        Shown+=async(s,e)=>{
            var names=await Task.Run(()=>{var list=new System.Collections.Generic.List<string>();
                try{using(var q=new ManagementObjectSearcher("SELECT Name FROM Win32_VideoController"))
                    foreach(var item in q.Get())list.Add(Convert.ToString(item["Name"]));}catch(ManagementException){}catch(UnauthorizedAccessException){}
                return String.Join(" / ",list);});
            gpu.Text=names.Length==0?"CPU":names;
            if(names.IndexOf("NVIDIA",StringComparison.OrdinalIgnoreCase)>=0)backend="setup_nvidia";
            else if(System.Text.RegularExpressions.Regex.IsMatch(names,"AMD|Radeon|Intel",System.Text.RegularExpressions.RegexOptions.IgnoreCase))backend="setup_directml";
            acceleration.Text="Recommended accelerator: "+(backend=="setup_nvidia"?"NVIDIA CUDA":"DirectML")+" (optional)";
            acceleration.Visible=backend!=""&&!File.Exists(Host);
        };
        FormClosing+=(s,e)=>{if(busy)e.Cancel=true;};
    }
    async Task Install(){
        if(busy)return;busy=true;action.Enabled=false;acceleration.Enabled=false;
        string temp=null;
        try{
            if(!File.Exists(Host)){
                Directory.CreateDirectory(home);
                temp=Path.Combine(home,"setup-"+Guid.NewGuid().ToString("N"));Directory.CreateDirectory(temp);
                string zip=Path.Combine(AppDomain.CurrentDomain.BaseDirectory,asset);
                if(!File.Exists(zip)){
                    zip=Path.Combine(temp,asset);state.Text="Downloading required components…";
                    ServicePointManager.SecurityProtocol=SecurityProtocolType.Tls12;
                    using(var client=new WebClient()){
                        client.DownloadProgressChanged+=(s,e)=>progress.Value=Math.Max(0,Math.Min(100,e.ProgressPercentage));
                        await client.DownloadFileTaskAsync(new Uri("https://github.com/vlatk/akl/releases/download/v0.2.0/"+asset),zip);
                    }
                }
                progress.Style=ProgressBarStyle.Marquee;state.Text="Verifying and unpacking components…";
                await Task.Run(()=>{
                    string expected;using(var r=new StreamReader(Assembly.GetExecutingAssembly().GetManifestResourceStream("payload.sha256")))expected=r.ReadToEnd().Trim();
                    using(var f=File.OpenRead(zip))using(var sha=SHA256.Create())
                        if(!String.Equals(BitConverter.ToString(sha.ComputeHash(f)).Replace("-",""),expected,StringComparison.OrdinalIgnoreCase))throw new IOException("Package checksum mismatch.");
                    ZipFile.ExtractToDirectory(zip,temp);
                    Directory.Move(Path.Combine(temp,"Any-Karaoke-Locally"),Installed);
                });
                if(acceleration.Checked && backend!=""){
                    state.Text="Installing and testing the optional accelerator…";
                    int code=await Task.Run(()=>{using(var proc=Process.Start(new ProcessStartInfo(Path.Combine(Installed,"runtime","python.exe"),"-m tools."+backend){WorkingDirectory=Installed,UseShellExecute=false,CreateNoWindow=true})){proc.WaitForExit();return proc.ExitCode;}});
                    if(code!=0)MessageBox.Show(this,"The CPU engine is ready. You can retry GPU setup in Settings.","AKL");
                }
            }
            Process.Start(new ProcessStartInfo(Host){WorkingDirectory=Installed});busy=false;Close();
        }catch(Exception ex){state.Text=ex.Message;action.Text=File.Exists(Host)?"Open AKL":"Retry";}
        finally{if(temp!=null && Directory.Exists(temp))try{Directory.Delete(temp,true);}catch(IOException){}
            busy=false;if(!IsDisposed){action.Enabled=true;acceleration.Enabled=true;progress.Style=ProgressBarStyle.Blocks;}}
    }
}