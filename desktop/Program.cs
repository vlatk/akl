using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

internal static class Program
{
    [STAThread]
    private static void Main(string[] args)
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        var root = Path.GetFullPath(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, ".."));
        using (var app = new OperatorWindow(root, Array.IndexOf(args, "--check") >= 0))
            Application.Run(app);
    }
}

internal sealed class OperatorWindow : Form
{
    private readonly string root;
    private readonly bool check;
    private readonly WebView2 view = new WebView2 { Dock = DockStyle.Fill };
    private CoreWebView2Environment environment;
    private Process server;
    private Uri origin;
    private Form stage;

    public OperatorWindow(string root, bool check)
    {
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        this.root = root;
        this.check = check;
        Text = "Any Karaoke Locally (AKL)";
        Width = 1440;
        Height = 920;
        MinimumSize = new Size(850, 620);
        if (Screen.PrimaryScreen.WorkingArea.Width < Width ||
            Screen.PrimaryScreen.WorkingArea.Height < Height)
            WindowState = FormWindowState.Maximized;
        BackColor = Color.FromArgb(16, 22, 27);
        StartPosition = FormStartPosition.CenterScreen;
        Controls.Add(view);
        Shown += Start;
        FormClosed += Stop;
    }

    private async void Start(object sender, EventArgs args)
    {
        try
        {
            if (!await EnsureWebViewRuntime())
            {
                Close();
                return;
            }
            var python = Path.Combine(root, "runtime", "python.exe");
            if (!File.Exists(python))
                throw new InvalidOperationException("Run Setup-Working-Folder.cmd first.");
            server = Process.Start(new ProcessStartInfo(python, "-E -s -m karaoke --no-browser --stop-on-stdin")
            {
                WorkingDirectory = root,
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardInput = true
            });
            var address = server.StandardOutput.ReadLineAsync();
            if (await Task.WhenAny(address, Task.Delay(15000)) != address ||
                !Uri.TryCreate(await address, UriKind.Absolute, out origin) ||
                origin.Scheme != "http" || origin.Host != "127.0.0.1")
                throw new InvalidOperationException("The local karaoke service did not start.");
            string data = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "RRM Karaoke", "DesktopProfile");
            environment = await CoreWebView2Environment.CreateAsync(null, data);
            await view.EnsureCoreWebView2Async(environment);
            BindFullscreen(this, view.CoreWebView2);
            view.CoreWebView2.Settings.AreDevToolsEnabled = false;
            view.CoreWebView2.NewWindowRequested += OpenWindow;
            if (check)
                view.CoreWebView2.NavigationCompleted += CheckNavigation;
            view.Source = origin;
        }
        catch (Exception error)
        {
            Environment.ExitCode = 1;
            if (!check) MessageBox.Show(this, error.Message, "Any Karaoke Locally", MessageBoxButtons.OK, MessageBoxIcon.Error);
            Close();
        }
    }

    private static bool HasWebViewRuntime()
    {
        try { return !String.IsNullOrEmpty(CoreWebView2Environment.GetAvailableBrowserVersionString(null)); }
        catch (WebView2RuntimeNotFoundException) { return false; }
    }

    private async Task<bool> EnsureWebViewRuntime()
    {
        if (HasWebViewRuntime()) return true;
        var installer = Path.Combine(root, "prerequisites", "MicrosoftEdgeWebView2RuntimeInstallerX64.exe");
        if (check || !File.Exists(installer))
            throw new InvalidOperationException("Microsoft Edge WebView2 Runtime is required.");
        var answer = MessageBox.Show(this,
            "AKL requires Microsoft Edge WebView2 Runtime. Install it from the included offline installer?",
            "Any Karaoke Locally", MessageBoxButtons.YesNo, MessageBoxIcon.Question);
        if (answer != DialogResult.Yes) return false;
        using (var process = Process.Start(new ProcessStartInfo(installer, "/silent /install") {
            UseShellExecute = true, WindowStyle = ProcessWindowStyle.Hidden }))
        {
            await Task.Run((Action)process.WaitForExit);
        }
        if (!HasWebViewRuntime())
            throw new InvalidOperationException("WebView2 Runtime installation did not complete.");
        return true;
    }

    private async void CheckNavigation(object sender, CoreWebView2NavigationCompletedEventArgs args)
    {
        string desk = args.IsSuccess ? await view.CoreWebView2.ExecuteScriptAsync(
            "Boolean(document.querySelector('#packTab') && document.querySelector('#mixVoice') && document.querySelector('#previewIntro') && document.querySelector('#wallClock').textContent && document.querySelector('#catalogRows tr'))") : "false";
        Environment.ExitCode = desk == "true" ? 0 : 1;
        Close();
    }

    private static void BindFullscreen(Form form, CoreWebView2 core)
    {
        FormWindowState previous = form.WindowState;
        Rectangle bounds = form.Bounds;
        core.ContainsFullScreenElementChanged += (sender, args) =>
        {
            if (form.IsDisposed) return;
            if (core.ContainsFullScreenElement)
            {
                var screen = Screen.FromControl(form);
                previous = form.WindowState;
                bounds = previous == FormWindowState.Normal ? form.Bounds : form.RestoreBounds;
                form.WindowState = FormWindowState.Normal;
                form.FormBorderStyle = FormBorderStyle.None;
                form.Bounds = screen.Bounds;
            }
            else
            {
                form.FormBorderStyle = FormBorderStyle.Sizable;
                form.Bounds = bounds;
                form.WindowState = previous;
            }
        };
    }

    private async void OpenWindow(object sender, CoreWebView2NewWindowRequestedEventArgs args)
    {
        Uri target;
        if (!Uri.TryCreate(args.Uri, UriKind.Absolute, out target))
        {
            args.Handled = true;
            return;
        }
        bool localStage = target.Scheme == origin.Scheme && target.Host == origin.Host &&
                          target.Port == origin.Port && target.AbsolutePath == "/stage";
        if (!localStage)
        {
            args.Handled = true;
            if (args.IsUserInitiated && (target.Scheme == "https" || target.Scheme == "http"))
                Process.Start(new ProcessStartInfo(target.AbsoluteUri) { UseShellExecute = true });
            return;
        }
        if (stage != null && !stage.IsDisposed)
        {
            args.Handled = true;
            stage.Activate();
            return;
        }
        CoreWebView2Deferral deferral = args.GetDeferral();
        try
        {
            var display = Array.Find(Screen.AllScreens, item => !item.Primary) ?? Screen.FromControl(this);
            stage = new Form {
                FormBorderStyle = FormBorderStyle.None, ShowInTaskbar = false, TopMost = true,
                StartPosition = FormStartPosition.Manual, Bounds = display.Bounds, BackColor = Color.Black
            };
            var output = new WebView2 { Dock = DockStyle.Fill };
            stage.Controls.Add(output);
            stage.Show();
            await output.EnsureCoreWebView2Async(environment);
            output.CoreWebView2.WebMessageReceived += (s, e) =>
            {
                if (e.WebMessageAsJson == "\"close-stage\"" && stage != null && !stage.IsDisposed)
                    stage.BeginInvoke(new Action(stage.Close));
            };
            output.CoreWebView2.NewWindowRequested += (s, e) => { e.Handled = true; };
            args.NewWindow = output.CoreWebView2;
            args.Handled = true;
        }
        catch (Exception error)
        {
            if (stage != null) stage.Close();
            args.Handled = true;
            MessageBox.Show(this, error.Message, "Scene output");
        }
        finally { deferral.Complete(); }
    }

    private void Stop(object sender, FormClosedEventArgs args)
    {
        if (stage != null) stage.Close();
        if (server == null) return;
        try
        {
            if (!server.HasExited)
            {
                server.StandardInput.WriteLine("quit");
                server.StandardInput.Close();
                if (!server.WaitForExit(3500)) server.Kill();
            }
        }
        catch (InvalidOperationException) { }
        catch (IOException) { }
        finally { server.Dispose(); }
    }
}
