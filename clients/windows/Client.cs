using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Net;
using System.Net.Http;
using System.Threading.Tasks;
using System.Runtime.Versioning;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

[assembly: TargetFramework(".NETFramework,Version=v4.8")]

internal static class Program
{
    [STAThread]
    private static int Main(string[] args)
    {
        if (args.Length > 0 && args[0] == "--validate-address")
        {
            Uri address;
            return args.Length == 2 && ParseAddress(args[1], out address) ? 0 : 1;
        }

        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Application.Run(new Workbench());
        return 0;
    }

    internal static bool ParseAddress(string input, out Uri address)
    {
        address = null;
        Uri candidate;
        if (String.IsNullOrWhiteSpace(input) || input.IndexOfAny(new[] { ' ', '\t', '\r', '\n', '"', '\\' }) >= 0 ||
            !Uri.TryCreate(input, UriKind.Absolute, out candidate) ||
            (candidate.Scheme != "http" && candidate.Scheme != "https") ||
            candidate.HostNameType == UriHostNameType.Unknown || candidate.Port < 1 ||
            candidate.UserInfo.Length != 0 || candidate.AbsolutePath != "/" ||
            candidate.Query.Length != 0 || candidate.Fragment.Length != 0)
        {
            return false;
        }
        address = candidate;
        return true;
    }
}

internal sealed class Workbench : Form
{
    private readonly string profile = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "CNC Assistant");
    private readonly ToolStripMenuItem settings = new ToolStripMenuItem("Настройки подключения…");
    private readonly ToolStripStatusLabel status = new ToolStripStatusLabel();
    private readonly WebView2 web = new WebView2 { Dock = DockStyle.Fill, Visible = false };
    private readonly HttpClient http = new HttpClient(new HttpClientHandler
    {
        AllowAutoRedirect = false,
        UseProxy = false
    })
    {
        Timeout = TimeSpan.FromSeconds(5)
    };
    private readonly Connection installed;
    private readonly string connectionFile;
    private Connection selected;
    private Uri node;

    internal Workbench()
    {
        Text = "ЧПУ.Технолог";
        Font = new Font("Segoe UI", 10F);
        AutoScaleDimensions = new SizeF(96F, 96F);
        AutoScaleMode = AutoScaleMode.Dpi;
        MinimumSize = new Size(590, 420);
        Size = new Size(1230, 810);
        StartPosition = FormStartPosition.CenterScreen;
        BackColor = Color.FromArgb(246, 246, 244);
        ForeColor = Color.FromArgb(20, 22, 26);

        connectionFile = Path.Combine(profile, "connection.txt");
        installed = Connection.ReadDefault(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "node.txt"));
        selected = installed.Load(connectionFile);

        var menu = new MenuStrip { BackColor = Color.White };
        var appMenu = new ToolStripMenuItem("Приложение");
        var exit = new ToolStripMenuItem("Выход");
        settings.ShortcutKeys = Keys.Control | Keys.Oemcomma;
        settings.Click += (sender, args) => OpenSettings();
        exit.Click += (sender, args) => Close();
        appMenu.DropDownItems.AddRange(new ToolStripItem[] { settings, new ToolStripSeparator(), exit });
        menu.Items.Add(appMenu);
        MainMenuStrip = menu;
        var statusBar = new StatusStrip { SizingGrip = false };
        statusBar.Items.Add(status);
        Controls.Add(web);
        Controls.Add(statusBar);
        Controls.Add(menu);
        Shown += async (sender, args) =>
        {
            if (!selected.Local && selected.Server.Length == 0)
            {
                ShowStatus("Выберите узел в настройках подключения.", false);
                OpenSettings();
                return;
            }
            settings.Enabled = false;
            try { await ConnectAsync(selected); }
            finally { if (!IsDisposed) settings.Enabled = true; }
        };
        FormClosed += (sender, args) => http.Dispose();
    }

    private void OpenSettings()
    {
        using (var dialog = new ConnectionDialog(selected, ConnectAsync)) dialog.ShowDialog(this);
    }

    private async Task<string> ConnectAsync(Connection choice)
    {
        Uri candidate;
        if (!Program.ParseAddress(choice.Address, out candidate))
            return ConnectionError("Введите адрес сервера вида http://192.168.1.20:8000/.");

        ShowStatus("Проверяем узел…", false);
        try
        {
            if (choice.Local)
            {
                string serviceError = await Task.Run((Func<string>)Connection.CheckWindowsServices);
                if (serviceError != null) return ConnectionError(serviceError);
            }
            using (var response = await http.GetAsync(new Uri(candidate, "/health")))
            {
                if (response.StatusCode != HttpStatusCode.OK)
                    throw new HttpRequestException("Узел вернул HTTP " + (int)response.StatusCode + ".");
                if (response.Content.Headers.ContentType == null ||
                    response.Content.Headers.ContentType.MediaType != "application/json" ||
                    response.Content.Headers.ContentLength > 4096 ||
                    !IsReady(await response.Content.ReadAsStringAsync()))
                    throw new HttpRequestException("По адресу не найден API ЧПУ.Технолог.");
            }
            if (IsDisposed) return null;
            if (web.CoreWebView2 == null)
            {
                Directory.CreateDirectory(profile);
                var environment = await CoreWebView2Environment.CreateAsync(null, Path.Combine(profile, "WebView"));
                await web.EnsureCoreWebView2Async(environment);
                if (IsDisposed) return null;
                await web.CoreWebView2.AddScriptToExecuteOnDocumentCreatedAsync("window.cncDesktop = true;");
                if (IsDisposed) return null;
                ConfigureWebView(web.CoreWebView2);
            }
            node = candidate;
            selected = choice;
            web.CoreWebView2.Navigate(node.AbsoluteUri);
            web.Visible = true;
            File.WriteAllLines(connectionFile, new[] { installed.Key, choice.Mode, choice.Server });
            ShowStatus(choice.Local ? "Локальные службы Windows" : "Сервер · " + node.Authority, false);
            return null;
        }
        catch (WebView2RuntimeNotFoundException)
        {
            return ConnectionError("Для открытия WebUI установите Microsoft Edge WebView2 Runtime.");
        }
        catch (TaskCanceledException)
        {
            return ConnectionError("Узел не ответил вовремя. Проверьте адрес и повторите.");
        }
        catch (HttpRequestException error)
        {
            return ConnectionError("Не удалось подключиться. " + error.Message);
        }
        catch (Exception error)
        {
            return ConnectionError("Ошибка открытия WebUI. " + error.Message);
        }
    }

    private string ConnectionError(string message)
    {
        ShowStatus(message, true);
        return message;
    }

    private static bool IsReady(string json)
    {
        try
        {
            var parser = new JavaScriptSerializer { MaxJsonLength = 4096 };
            var value = parser.Deserialize<Dictionary<string, string>>(json);
            return value != null && value.ContainsKey("status") && value["status"] == "ok";
        }
        catch (ArgumentException) { return false; }
        catch (InvalidOperationException) { return false; }
    }

    private bool IsNodeUrl(string value)
    {
        Uri uri;
        return node != null && Uri.TryCreate(value, UriKind.Absolute, out uri) &&
            uri.Scheme == node.Scheme && uri.IdnHost == node.IdnHost && uri.Port == node.Port &&
            uri.UserInfo.Length == 0;
    }

    private void ConfigureWebView(CoreWebView2 core)
    {
        web.ZoomFactor = 1;
        core.Settings.AreHostObjectsAllowed = false;
        core.Settings.IsWebMessageEnabled = false;
        ulong workspaceNavigation = 0;
        core.NavigationStarting += (sender, args) =>
        {
            args.Cancel = !IsNodeUrl(args.Uri);
            if (!args.Cancel && new Uri(args.Uri).AbsolutePath == node.AbsolutePath)
                workspaceNavigation = args.NavigationId;
        };
        core.NewWindowRequested += (sender, args) =>
        {
            args.Handled = true;
            if (IsNodeUrl(args.Uri)) core.Navigate(args.Uri);
        };
        core.NavigationCompleted += (sender, args) =>
        {
            if (args.NavigationId != workspaceNavigation) return;
            if (args.IsSuccess)
                ShowStatus(selected.Local ? "Локальные службы Windows" : "Сервер · " + node.Authority, false);
            else if (args.WebErrorStatus != CoreWebView2WebErrorStatus.OperationCanceled)
                ShowStatus("WebUI не загрузилась. Повторите подключение к узлу.", true);
        };
    }

    private void ShowStatus(string message, bool error)
    {
        if (IsDisposed) return;
        status.ForeColor = error ? Color.FromArgb(161, 17, 26) : Color.FromArgb(65, 72, 81);
        status.Text = message;
    }
}
