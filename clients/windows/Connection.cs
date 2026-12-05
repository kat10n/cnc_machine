using System;
using System.ComponentModel;
using System.Drawing;
using System.IO;
using System.ServiceProcess;
using System.Threading.Tasks;
using System.Windows.Forms;

internal sealed class Connection
{
    internal const string LocalAddress = "http://127.0.0.1:8000/";

    internal readonly bool Local;
    internal readonly string Server;

    internal Connection(bool local, string server)
    {
        Local = local;
        Server = server ?? "";
    }

    internal string Address { get { return Local ? LocalAddress : Server; } }
    internal string Mode { get { return Local ? "local" : "remote"; } }
    internal string Key { get { return Mode + "|" + Server; } }

    internal static Connection ReadDefault(string path)
    {
        string[] lines = ReadLines(path);
        if (lines.Length > 0 && (lines[0] == "local" || lines[0] == "remote"))
            return new Connection(lines[0] == "local", lines.Length > 1 ? lines[1] : "");
        Uri previous;
        if (lines.Length == 1 && Program.ParseAddress(lines[0], out previous))
            return new Connection(previous.AbsoluteUri == LocalAddress, previous.AbsoluteUri);
        return new Connection(false, "");
    }

    internal Connection Load(string path)
    {
        string[] lines = ReadLines(path);
        if (lines.Length == 3 && lines[0] == Key && (lines[1] == "local" || lines[1] == "remote"))
            return new Connection(lines[1] == "local", lines[2]);
        Uri previous;
        if (lines.Length == 2 && Program.ParseAddress(lines[1], out previous))
            return new Connection(Local, previous.AbsoluteUri);
        return this;
    }

    internal static string CheckWindowsServices()
    {
        string api = CheckService("CncAssistantApi", "API");
        return api ?? CheckService("CncAssistantPipeline", "воркер расчёта");
    }

    private static string CheckService(string name, string title)
    {
        try
        {
            using (var service = new ServiceController(name))
            {
                if (service.Status != ServiceControllerStatus.Running)
                    return "Не удалось подключиться. Служба «" + title + "» не запущена.";
            }
        }
        catch (InvalidOperationException error)
        {
            var detail = error.InnerException as Win32Exception;
            if (detail != null && detail.NativeErrorCode == 1060)
                return "Не удалось подключиться. Локальный узел не установлен.";
            return "Не удалось проверить службу «" + title + "». Проверьте её в «Службах Windows».";
        }
        return null;
    }

    private static string[] ReadLines(string path)
    {
        try { return File.ReadAllLines(path); }
        catch (IOException) { return new string[0]; }
        catch (UnauthorizedAccessException) { return new string[0]; }
    }
}

internal sealed class ConnectionDialog : Form
{
    private readonly CheckBox local = new CheckBox { Text = "Использовать локальные службы Windows", AutoSize = true };
    private readonly Label serverLabel = new Label { Text = "Адрес сервера API", AutoSize = true };
    private readonly TextBox server = new TextBox { Dock = DockStyle.Fill, AccessibleName = "Адрес сервера API" };
    private readonly Label status = new Label { Dock = DockStyle.Fill, AccessibleName = "Состояние подключения" };
    private readonly Button apply = new Button { AutoSize = true, Text = "Проверить и подключиться" };
    private readonly Button cancel = new Button { AutoSize = true, Text = "Отмена", DialogResult = DialogResult.Cancel };

    internal ConnectionDialog(Connection selected, Func<Connection, Task<string>> connect)
    {
        Text = "Настройки подключения";
        Font = new Font("Segoe UI", 10F);
        AutoScaleDimensions = new SizeF(96F, 96F);
        AutoScaleMode = AutoScaleMode.Dpi;
        ClientSize = new Size(535, 250);
        FormBorderStyle = FormBorderStyle.FixedDialog;
        StartPosition = FormStartPosition.CenterParent;
        MaximizeBox = false;
        MinimizeBox = false;
        ShowInTaskbar = false;
        BackColor = Color.White;
        local.Checked = selected.Local;
        server.Text = selected.Server;

        var layout = new TableLayoutPanel
        {
            Dock = DockStyle.Fill,
            Padding = new Padding(20, 16, 20, 14),
            ColumnCount = 1,
            RowCount = 6
        };
        for (int i = 0; i < 4; i++) layout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        layout.RowStyles.Add(new RowStyle(SizeType.Percent, 100F));
        layout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        var hint = new Label
        {
            AutoSize = true,
            ForeColor = Color.FromArgb(65, 72, 81),
            Margin = new Padding(3, 0, 0, 14),
            Text = "Для общего узла снимите флажок и укажите адрес сервера."
        };
        var buttons = new FlowLayoutPanel { Dock = DockStyle.Fill, AutoSize = true, FlowDirection = FlowDirection.RightToLeft };
        buttons.Controls.Add(apply);
        buttons.Controls.Add(cancel);
        layout.Controls.Add(local, 0, 0);
        layout.Controls.Add(hint, 0, 1);
        layout.Controls.Add(serverLabel, 0, 2);
        layout.Controls.Add(server, 0, 3);
        layout.Controls.Add(status, 0, 4);
        layout.Controls.Add(buttons, 0, 5);
        Controls.Add(layout);

        AcceptButton = apply;
        CancelButton = cancel;
        SetInputState(false);
        local.CheckedChanged += (sender, args) => { SetInputState(false); status.Text = ""; };
        server.TextChanged += (sender, args) => { status.Text = ""; };
        apply.Click += async (sender, args) =>
        {
            SetInputState(true);
            status.ForeColor = SystemColors.ControlText;
            status.Text = "Проверяем подключение…";
            try
            {
                string error = await connect(new Connection(local.Checked, server.Text.Trim()));
                if (IsDisposed) return;
                if (error == null)
                {
                    DialogResult = DialogResult.OK;
                    return;
                }
                status.ForeColor = Color.FromArgb(161, 17, 26);
                status.Text = error;
            }
            finally { if (!IsDisposed) SetInputState(false); }
        };
        FormClosing += (sender, args) => { if (!apply.Enabled && DialogResult != DialogResult.OK) args.Cancel = true; };
    }

    private void SetInputState(bool checking)
    {
        apply.Enabled = !checking;
        cancel.Enabled = !checking;
        local.Enabled = !checking;
        serverLabel.Enabled = !local.Checked;
        server.Enabled = !checking && !local.Checked;
    }
}
