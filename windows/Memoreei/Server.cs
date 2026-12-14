using System;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Threading;
using System.Threading.Tasks;

namespace Memoreei
{
    enum ServerState { Starting, Running, PortInUse, Stopped }

    /// <summary>Runs `memoreei serve --http` as a child process, and keeps it running.
    /// The Windows twin of macos/Memoreei/Server.swift.</summary>
    sealed class Server
    {
        public event Action Changed;
        /// <summary>The dashboard's Stop: the server left because it was asked to, and the
        /// app goes too.</summary>
        public event Action AskedToQuit;

        public ServerState State { get; private set; } = ServerState.Stopped;
        public string Reason { get; private set; } = "Not started";
        public readonly int Port = Settings.Port;

        /// <summary>Listen on this computer only (127.0.0.1), whatever MEMOREEI_HOST says, until
        /// setup's welcome is done with: listening beyond it is what makes Windows Firewall
        /// ask, and the welcome says so first. Loopback is all the dashboard and Memoreei
        /// Cloud's relay (outbound) need.</summary>
        public bool LoopbackOnly;

        readonly SynchronizationContext ui = SynchronizationContext.Current ?? new SynchronizationContext();
        Process process;
        bool stopping;
        int restarts;
        string stopFile;

        void Set(ServerState state, string reason = null)
        {
            if (State == state && Reason == reason) return;
            State = state;
            Reason = reason;
            ui.Post(_ => Changed?.Invoke(), null);
        }

        /// <summary>The environment every Python child gets: the bundle's packages and model,
        /// bytecode cached in Local AppData rather than beside the program.</summary>
        public static void Prepare(ProcessStartInfo info)
        {
            var env = info.EnvironmentVariables;
            foreach (var name in new[] { "PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP", "VIRTUAL_ENV" })
                env.Remove(name);
            env["PYTHONNOUSERSITE"] = "1";
            env["PYTHONPYCACHEPREFIX"] = Path.Combine(Paths.Cache, "pycache");
            env["PYTHONUNBUFFERED"] = "1";
            env["PYTHONUTF8"] = "1";
            env["PYTHONIOENCODING"] = "utf-8";
            env["FASTEMBED_CACHE_PATH"] = Paths.Models;
            env["HF_HUB_OFFLINE"] = "1";
            env["MEMOREEI_APP"] = "1";
            // So the dashboard's Start at login switch writes the Run value this app would.
            env["MEMOREEI_APP_EXECUTABLE"] = Process.GetCurrentProcess().MainModule.FileName;
            env["MEMOREEI_HOME"] = Paths.Home;
            env["MEMOREEI_PARENT_PID"] = Process.GetCurrentProcess().Id.ToString();
            info.UseShellExecute = false;
            info.CreateNoWindow = true;
            info.WorkingDirectory = Paths.Home;
            info.StandardOutputEncoding = Encoding.UTF8;
            info.StandardErrorEncoding = Encoding.UTF8;
        }

        public void Start()
        {
            if (process != null) return;
            stopping = false;
            // A server left behind by a copy of the app that crashed notices within seconds
            // (MEMOREEI_PARENT_PID) and exits; give it the chance before calling the port taken.
            var holder = PortHolder(Port);
            var deadline = DateTime.UtcNow.AddSeconds(10);
            while (holder == "another Memoreei" && DateTime.UtcNow < deadline)
            {
                Thread.Sleep(500);
                holder = PortHolder(Port);
            }
            if (holder != null)
            {
                Set(ServerState.PortInUse, holder);
                Log.App($"port {Port} is in use by {holder}; not starting");
                return;
            }
            Set(ServerState.Starting);
            Log.RotateIfLarge();
            TryDelete(Paths.QuitRequested);  // a stale request

            var info = new ProcessStartInfo(Paths.ServerExe,
                "-m memoreei serve --http" + (LoopbackOnly ? " --host 127.0.0.1" : ""))
            {
                RedirectStandardOutput = true,
                RedirectStandardError = true,
            };
            Prepare(info);
            stopFile = Path.Combine(Paths.State, "stop-" + Guid.NewGuid().ToString("N"));
            info.EnvironmentVariables["MEMOREEI_STOP_FILE"] = stopFile;
            var p = new Process { StartInfo = info, EnableRaisingEvents = true };
            p.OutputDataReceived += (s, e) => { if (e.Data != null) Log.Write(e.Data); };
            p.ErrorDataReceived += (s, e) => { if (e.Data != null) Log.Write(e.Data); };
            p.Exited += (s, e) => ui.Post(_ => Exited(p), null);
            try
            {
                p.Start();
            }
            catch (Exception ex)
            {
                Set(ServerState.Stopped, "Couldn't start the server: " + ex.Message);
                Log.App("couldn't start the server: " + ex);
                return;
            }
            p.BeginOutputReadLine();
            p.BeginErrorReadLine();
            process = p;
            Log.App($"started server, pid {p.Id}, port {Port}" + (LoopbackOnly ? ", this computer only for now" : ""));
            WaitUntilListening(p);
        }

        /// <summary>Setup is over: from now on listen where MEMOREEI_HOST says, restarting the
        /// server if it's on loopback and that's somewhere else.</summary>
        public void ListenAsConfigured()
        {
            if (!LoopbackOnly) return;
            LoopbackOnly = false;
            var host = Settings.Host;
            if (process == null || host == "127.0.0.1" || host == "localhost" || host == "::1") return;
            Log.App($"setup is done; restarting the server to listen on {host}");
            Restart();
        }

        /// <summary>Ask the server to stop (it watches for its stop file), and make it after
        /// eight seconds.</summary>
        public void Stop()
        {
            stopping = true;
            var p = process;
            process = null;
            if (p == null || p.HasExited) { Set(ServerState.Stopped, "Stopped"); return; }
            try { File.WriteAllText(stopFile, ""); } catch (IOException) { } catch (UnauthorizedAccessException) { }
            if (!p.WaitForExit(8000))
            {
                Log.App("the server didn't stop in time; ending it");
                try { p.Kill(); } catch (InvalidOperationException) { } catch (System.ComponentModel.Win32Exception) { }
                p.WaitForExit(5000);
            }
            TryDelete(stopFile);
            Set(ServerState.Stopped, "Stopped");
        }

        public void Restart()
        {
            Stop();
            restarts = 0;
            Start();
        }

        void Exited(Process p)
        {
            TryDelete(stopFile);
            if (p != process) return;  // one Stop() already waited for
            process = null;
            if (stopping) return;
            if (File.Exists(Paths.QuitRequested))
            {
                TryDelete(Paths.QuitRequested);
                Set(ServerState.Stopped, "Stopped");
                AskedToQuit?.Invoke();
                return;
            }
            Log.App($"server exited unexpectedly (status {p.ExitCode})");
            restarts += 1;
            if (restarts > 5)
            {
                Set(ServerState.Stopped, "The server keeps stopping. See the log.");
                return;
            }
            Set(ServerState.Starting);
            var delay = (int)Math.Min(60, Math.Pow(2, restarts)) * 1000;
            Task.Delay(delay).ContinueWith(_ => ui.Post(__ => { if (!stopping) Start(); }, null));
        }

        void WaitUntilListening(Process p)
        {
            var started = DateTime.UtcNow;
            Task.Run(async () =>
            {
                while (process == p && !p.HasExited)
                {
                    if (CanConnect(Port))
                    {
                        Set(ServerState.Running);
                        // A clean start resets the crash backoff after it has stayed up a while.
                        await Task.Delay(60_000);
                        if (process == p && State == ServerState.Running) restarts = 0;
                        return;
                    }
                    if ((DateTime.UtcNow - started).TotalSeconds > 180)
                    {
                        Set(ServerState.Stopped, "The server didn't start listening. See the log.");
                        return;
                    }
                    await Task.Delay(500);
                }
            });
        }

        // ── Running the CLI ──────────────────────────────────────────────────

        /// <summary>`memoreei args…` with the bundled Python: its stdout, or null if it failed.</summary>
        public static Task<string> RunCli(string args)
        {
            return Task.Run(() =>
            {
                var info = new ProcessStartInfo(Paths.ServerExe, "-m memoreei " + args)
                {
                    RedirectStandardOutput = true,
                    RedirectStandardError = true,
                };
                Prepare(info);
                try
                {
                    using (var p = Process.Start(info))
                    {
                        var err = p.StandardError.ReadToEndAsync();
                        var output = p.StandardOutput.ReadToEnd();
                        p.WaitForExit();
                        var errors = err.Result;
                        if (errors.Length > 0) Log.Write(errors.TrimEnd());
                        return p.ExitCode == 0 ? output.Trim() : null;
                    }
                }
                catch (Exception ex)
                {
                    Log.App($"couldn't run memoreei {args}: {ex.Message}");
                    return null;
                }
            });
        }

        // ── The port ────────────────────────────────────────────────────────

        public static bool CanConnect(int port)
        {
            try
            {
                using (var client = new TcpClient())
                {
                    var connect = client.ConnectAsync(IPAddress.Loopback, port);
                    return connect.Wait(1000) && client.Connected;
                }
            }
            catch (Exception) { return false; }
        }

        /// <summary>What's on the port: null if nothing, "another Memoreei" if its dashboard
        /// answers as one, else "another program".</summary>
        public static string PortHolder(int port)
        {
            if (!CanConnect(port)) return null;
            try
            {
                var request = (HttpWebRequest)WebRequest.Create($"http://127.0.0.1:{port}/admin/");
                request.Timeout = 3000;
                request.Proxy = null;
                using (request.GetResponse()) { }
            }
            catch (WebException ex) when (ex.Response is HttpWebResponse r && (int)r.StatusCode == 401)
            {
                using (var reader = new StreamReader(r.GetResponseStream()))
                    if (reader.ReadToEnd().IndexOf("memoreei", StringComparison.OrdinalIgnoreCase) >= 0)
                        return "another Memoreei";
            }
            catch (Exception) { }
            return "another program";
        }

        static void TryDelete(string path)
        {
            if (path == null) return;
            try { File.Delete(path); } catch (IOException) { } catch (UnauthorizedAccessException) { }
        }
    }
}
