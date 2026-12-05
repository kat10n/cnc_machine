using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Net;
using System.Net.Http;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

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
    private const string LocalAddress = "http://127.0.0.1:8000/";
    private readonly string profile = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "CNC Assistant");
    private readonly TextBox address = new TextBox { Dock = DockStyle.Fill, AccessibleName = "Адрес узла" };
    private readonly Button connect = new Button { AutoSize = true, Text = "Подключиться" };
    private readonly Label status = new Label { AutoSize = true, Dock = DockStyle.Fill };
    private readonly WebView2 web = new WebView2 { Dock = DockStyle.Fill, Visible = false };
    private readonly HttpClient http = new HttpClient(new HttpClientHandler
    {
        AllowAutoRedirect = false,
        UseProxy = false
    })
    {
        Timeout = TimeSpan.FromSeconds(5)
    };
    private readonly string installedAddress;
    private Uri node;

    internal Workbench()
    {
        Text = "ЧПУ.Технолог";
        Font = new Font("Segoe UI", 10F);
        MinimumSize = new Size(590, 420);
        Size = new Size(1230, 810);
        StartPosition = FormStartPosition.CenterScreen;
        AutoScaleMode = AutoScaleMode.Dpi;
        BackColor = Color.FromArgb(246, 246, 244);
        ForeColor = Color.FromArgb(20, 22, 26);

        installedAddress = ReadAddress(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "node.txt"), LocalAddress);
        address.Text = SavedAddress();
        address.Margin = new Padding(12, 4, 12, 4);
        connect.Margin = new Padding(0, 2, 0, 2);
        connect.Padding = new Padding(8, 2, 8, 2);
        status.Margin = new Padding(0, 6, 0, 2);

        var bar = new TableLayoutPanel
        {
            Dock = DockStyle.Top,
            AutoSize = true,
            ColumnCount = 3,
            RowCount = 2,
            Padding = new Padding(16, 10, 16, 8),
            BackColor = Color.White
        };
        bar.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
        bar.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100F));
        bar.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
        var label = new Label { Text = "&Адрес узла", AutoSize = true, Anchor = AnchorStyles.Left };
        bar.Controls.Add(label, 0, 0);
        bar.Controls.Add(address, 1, 0);
        bar.Controls.Add(connect, 2, 0);
        bar.Controls.Add(status, 0, 1);
        bar.SetColumnSpan(status, 3);

        Controls.Add(web);
        Controls.Add(bar);
        connect.Click += async (sender, args) => await ConnectAsync();
        address.KeyDown += async (sender, args) =>
        {
            if (args.KeyCode != Keys.Enter) return;
            args.SuppressKeyPress = true;
            await ConnectAsync();
        };
        Shown += async (sender, args) => await ConnectAsync();
        FormClosed += (sender, args) => http.Dispose();
    }

    private static string ReadAddress(string path, string fallback)
    {
        try
        {
            Uri candidate;
            if (Program.ParseAddress(File.ReadAllText(path).Trim(), out candidate)) return candidate.AbsoluteUri;
        }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
        return fallback;
    }

    private string SavedAddress()
    {
        try
        {
            string[] lines = File.ReadAllLines(Path.Combine(profile, "connection.txt"));
            Uri candidate;
            if (lines.Length == 2 && lines[0] == installedAddress && Program.ParseAddress(lines[1], out candidate))
                return candidate.AbsoluteUri;
        }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
        return installedAddress;
    }

    private async Task ConnectAsync()
    {
        if (!connect.Enabled) return;
        Uri candidate;
        if (!Program.ParseAddress(address.Text.Trim(), out candidate))
        {
            ShowStatus("Введите адрес вида http://192.168.1.20:8000/.", true);
            return;
        }

        connect.Enabled = false;
        address.ReadOnly = true;
        ShowStatus("Проверяем узел…", false);
        try
        {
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
            if (IsDisposed) return;
            if (web.CoreWebView2 == null)
            {
                Directory.CreateDirectory(profile);
                var environment = await CoreWebView2Environment.CreateAsync(null, Path.Combine(profile, "WebView"));
                await web.EnsureCoreWebView2Async(environment);
                if (IsDisposed) return;
                ConfigureWebView(web.CoreWebView2);
            }
            node = candidate;
            web.CoreWebView2.Navigate(node.AbsoluteUri);
            web.Visible = true;
            address.Text = node.AbsoluteUri;
            File.WriteAllLines(Path.Combine(profile, "connection.txt"), new[] { installedAddress, node.AbsoluteUri });
            ShowStatus("Узел доступен", false);
        }
        catch (WebView2RuntimeNotFoundException)
        {
            ShowStatus("Для открытия WebUI установите Microsoft Edge WebView2 Runtime.", true);
        }
        catch (TaskCanceledException)
        {
            ShowStatus("Узел не ответил вовремя. Проверьте адрес и повторите.", true);
        }
        catch (HttpRequestException error)
        {
            ShowStatus("Не удалось подключиться. " + error.Message, true);
        }
        catch (Exception error)
        {
            ShowStatus("Ошибка открытия WebUI. " + error.Message, true);
        }
        finally
        {
            if (!IsDisposed) { connect.Enabled = true; address.ReadOnly = false; }
        }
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
        core.Settings.AreHostObjectsAllowed = false;
        core.Settings.IsWebMessageEnabled = false;
        core.NavigationStarting += (sender, args) => { args.Cancel = !IsNodeUrl(args.Uri); };
        core.NewWindowRequested += (sender, args) =>
        {
            args.Handled = true;
            if (IsNodeUrl(args.Uri)) core.Navigate(args.Uri);
        };
        core.NavigationCompleted += (sender, args) =>
        {
            if (!args.IsSuccess && args.WebErrorStatus != CoreWebView2WebErrorStatus.OperationCanceled)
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
