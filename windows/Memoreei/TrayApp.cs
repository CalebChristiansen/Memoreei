using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;

namespace Memoreei
{
    /// <summary>Memoreei in the notification area. The server runs as long as the app does:
    /// quitting one stops the other, and Start at login brings both back. The Windows twin
    /// of macos/Memoreei/main.swift.</summary>
    sealed class TrayApp : ApplicationContext
    {
        readonly SynchronizationContext ui = SynchronizationContext.Current;
        readonly Server server = new Server();
        readonly Updates updates = new Updates();
        readonly NotifyIcon tray;
        readonly Icon icon;
        readonly bool atLogin;
        Welcome welcome;
        bool openWhenReady;
        FileSystemWatcher notes;

        readonly ToolStripMenuItem statusLine = new ToolStripMenuItem("Starting…") { Enabled = false };
        readonly ToolStripMenuItem openItem = new ToolStripMenuItem("Open Dashboard");
        readonly ToolStripMenuItem connectionsItem = new ToolStripMenuItem("Connections…");
        readonly ToolStripMenuItem emailItem = new ToolStripMenuItem("Add Gmail Account…");
        readonly ToolStripMenuItem retryItem = new ToolStripMenuItem("Start Server");
        readonly ToolStripMenuItem loginItem = new ToolStripMenuItem("Start at Login");
        readonly ToolStripMenuItem logItem = new ToolStripMenuItem("Show Log");
        readonly ToolStripMenuItem updateItem = new ToolStripMenuItem("Update…");
        readonly ToolStripMenuItem aboutItem = new ToolStripMenuItem("About Memoreei");
        readonly ToolStripMenuItem quitItem = new ToolStripMenuItem("Quit Memoreei");

        public TrayApp(bool atLogin, EventWaitHandle showSignal)
        {
            this.atLogin = atLogin;
            Paths.EnsureDirectories();
            using (var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("Memoreei.ico"))
                icon = new Icon(stream);

            var menu = new ContextMenuStrip();
            menu.Items.AddRange(new ToolStripItem[] {
                statusLine, new ToolStripSeparator(),
                openItem, connectionsItem, emailItem, retryItem, new ToolStripSeparator(),
                loginItem, logItem, updateItem, aboutItem, new ToolStripSeparator(),
                quitItem,
            });
            openItem.Font = new Font(openItem.Font, FontStyle.Bold);
            openItem.Click += (s, e) => OpenPage(null);
            connectionsItem.Click += (s, e) => OpenPage("connections");
            emailItem.Click += (s, e) => OpenPage("sources/email");
            retryItem.Click += (s, e) => server.Restart();
            loginItem.Click += (s, e) => { Startup.Set(!Startup.IsOn); Refresh(); };
            logItem.Click += (s, e) => Shell(Paths.ServerLog);
            updateItem.Click += (s, e) => { if (updates.Available != null) Shell(updates.Available.Page); };
            aboutItem.Click += (s, e) => About();
            quitItem.Click += (s, e) => Quit();
            menu.Opening += (s, e) => Refresh();

            tray = new NotifyIcon { Icon = icon, Text = "Memoreei", ContextMenuStrip = menu, Visible = true };
            tray.MouseClick += (s, e) => { if (e.Button == MouseButtons.Left) OpenPage(null); };
            tray.BalloonTipClicked += (s, e) => OpenPage("connections");

            server.Changed += ServerChanged;
            server.AskedToQuit += () => { Log.App("quit from the dashboard"); ExitThread(); };
            updates.Changed += Refresh;

            // Another copy was opened: it signals, and leaves. Show what that person wanted.
            ThreadPool.RegisterWaitForSingleObject(showSignal, (_, __) =>
                ui.Post(___ => ShowRequested(), null), null, -1, false);

            Log.App($"Memoreei {AppInfo.Version} starting" + (atLogin ? " (at login)" : ""));
            var firstStart = !File.Exists(Paths.SetupDone);
            server.LoopbackOnly = firstStart;
            openWhenReady = !atLogin;
            server.Start();
            updates.Start();
            WatchNotifications();
            if (firstStart) ui.Post(_ => ShowWelcome(), null);
            Refresh();
        }

        // ── Setup ───────────────────────────────────────────────────────────

        void ShowWelcome()
        {
            if (welcome != null) { welcome.Activate(); return; }
            welcome = new Welcome(icon);
            welcome.FormClosed += (s, e) =>
            {
                var startAtLogin = welcome.StartAtLogin;
                welcome = null;
                try
                {
                    if (startAtLogin != Startup.IsOn || !Startup.Decided) Startup.Set(startAtLogin);
                }
                catch (Exception ex) { Log.App("couldn't set Start at login: " + ex.Message); }
                File.WriteAllText(Paths.SetupDone, AppInfo.Version);
                Log.App("setup window done");
                server.ListenAsConfigured();  // Windows Firewall asks now, if it's going to
                openWhenReady = true;
                OpenIfWaiting();
            };
            welcome.Show();
            welcome.Activate();
        }

        void ShowRequested()
        {
            if (welcome != null) { welcome.Activate(); return; }
            OpenPage(null);
        }

        // ── Menu ────────────────────────────────────────────────────────────

        void Refresh()
        {
            switch (server.State)
            {
                case ServerState.Starting: statusLine.Text = "Starting…"; break;
                case ServerState.Running: statusLine.Text = $"Running on port {server.Port}"; break;
                case ServerState.PortInUse: statusLine.Text = $"Port {server.Port} is taken"; break;
                default: statusLine.Text = server.Reason ?? "Stopped"; break;
            }
            var running = server.State == ServerState.Running;
            openItem.Enabled = connectionsItem.Enabled = emailItem.Enabled = running;
            retryItem.Visible = !running && server.State != ServerState.Starting;
            loginItem.Checked = Startup.IsOn;
            if (updates.Available != null)
            {
                updateItem.Text = $"Update to {updates.Available.Version}…";
                updateItem.Visible = true;
            }
            else updateItem.Visible = false;
            tray.Text = running ? "Memoreei" : "Memoreei: " + statusLine.Text.TrimEnd('…');
        }

        void ServerChanged()
        {
            Refresh();
            if (server.State == ServerState.Running) OpenIfWaiting();
            else if (server.State == ServerState.PortInUse)
                Alert($"Port {server.Port} is taken",
                      $"{Capitalise(server.Reason)} is using it. Quit that, then choose Start Server in the Memoreei menu.");
        }

        /// <summary>The dashboard, if it was asked for, once setup is out of the way and the
        /// server is on its final address.</summary>
        void OpenIfWaiting()
        {
            if (!openWhenReady || welcome != null || server.LoopbackOnly || server.State != ServerState.Running) return;
            openWhenReady = false;
            OpenPage(null);
        }

        async void OpenPage(string page)
        {
            if (server.State != ServerState.Running) { openWhenReady = true; return; }
            var url = await Server.RunCli("admin-url" + (page == null ? "" : " --page " + page));
            var link = url?.Split('\n').Last().Trim();
            if (string.IsNullOrEmpty(link) || !Regex.IsMatch(link, "^https?://"))
            {
                Alert("Couldn't open the dashboard", "See the log for what went wrong (Show Log in the Memoreei menu).");
                return;
            }
            Shell(link);
        }

        // ── Notifications from the server (service/_app.py notify) ───────────

        void WatchNotifications()
        {
            Directory.CreateDirectory(Paths.Notify);
            foreach (var stale in Directory.GetFiles(Paths.Notify)) TryDelete(stale);  // from before this start
            notes = new FileSystemWatcher(Paths.Notify, "*.json") { NotifyFilter = NotifyFilters.FileName };
            notes.Renamed += (s, e) => ui.Post(_ => ShowNote(e.FullPath), null);
            notes.Created += (s, e) => ui.Post(_ => ShowNote(e.FullPath), null);
            notes.EnableRaisingEvents = true;
        }

        void ShowNote(string path)
        {
            string text;
            try { text = File.ReadAllText(path); }
            catch (IOException) { return; }
            finally { TryDelete(path); }
            var title = Field(text, "title") ?? "Memoreei";
            var body = Field(text, "body") ?? "";
            tray.ShowBalloonTip(10_000, title, body, ToolTipIcon.Info);
        }

        static string Field(string json, string name)
        {
            var m = Regex.Match(json, "\"" + name + "\"\\s*:\\s*\"((?:[^\"\\\\]|\\\\.)*)\"");
            return m.Success ? Regex.Unescape(m.Groups[1].Value) : null;
        }

        // ── Actions ─────────────────────────────────────────────────────────

        void About()
        {
            MessageBox.Show($"Memoreei {AppInfo.Version}\n\nSearch your own messages from the AI apps you use.\n\n" +
                            $"Data: {Paths.Home}\nLog: {Paths.ServerLog}",
                            "About Memoreei", MessageBoxButtons.OK, MessageBoxIcon.Information);
        }

        void Quit()
        {
            var answer = MessageBox.Show("Apps searching your memoreeis lose access until you open it again.",
                                         "Quit Memoreei?", MessageBoxButtons.OKCancel, MessageBoxIcon.Question);
            if (answer != DialogResult.OK) return;
            Log.App("quit");
            ExitThread();
        }

        protected override void ExitThreadCore()
        {
            server.Stop();
            tray.Visible = false;
            tray.Dispose();
            notes?.Dispose();
            base.ExitThreadCore();
        }

        static void Alert(string title, string text) =>
            MessageBox.Show(text, title, MessageBoxButtons.OK, MessageBoxIcon.Warning);

        static void Shell(string target)
        {
            try { Process.Start(new ProcessStartInfo(target) { UseShellExecute = true }); }
            catch (Exception ex) { Log.App($"couldn't open {target}: {ex.Message}"); }
        }

        static string Capitalise(string s) => string.IsNullOrEmpty(s) ? s : char.ToUpper(s[0]) + s.Substring(1);

        static void TryDelete(string path)
        {
            try { File.Delete(path); } catch (IOException) { } catch (UnauthorizedAccessException) { }
        }
    }
}
