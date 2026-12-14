using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Text;

namespace Memoreei
{
    /// <summary>Where everything is: beside this exe, and in the person's Local AppData.
    /// The same places memoreei's Python looks (config.default_home, service/_app.py).</summary>
    static class Paths
    {
        /// <summary>%LOCALAPPDATA%\Programs\Memoreei, or wherever the installer put it.</summary>
        public static readonly string Install = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');

        /// <summary>The bundled CPython, renamed so Windows names it: the firewall's question
        /// and Task Manager say "Memoreei Server", not "Python".</summary>
        public static readonly string ServerExe = Path.Combine(Install, "server", "Memoreei Server.exe");
        public static readonly string Models = Path.Combine(Install, "models");

        /// <summary>%LOCALAPPDATA%\Memoreei: the default home, and the app's own folders.</summary>
        public static readonly string Root = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Memoreei");

        /// <summary>config.env and memoreei.db. MEMOREEI_HOME wins, as it does for the CLI.</summary>
        public static string Home
        {
            get
            {
                var custom = Environment.GetEnvironmentVariable("MEMOREEI_HOME");
                return string.IsNullOrEmpty(custom) ? Root : Environment.ExpandEnvironmentVariables(custom);
            }
        }

        /// <summary>Per person, whatever the home: flags, the quit request, notifications.</summary>
        public static readonly string State = Path.Combine(Root, "App");
        public static readonly string Logs = Path.Combine(Root, "Logs");
        public static readonly string Cache = Path.Combine(Root, "Cache");
        public static readonly string ServerLog = Path.Combine(Logs, "memoreei.log");
        public static readonly string QuitRequested = Path.Combine(State, "quit-requested");
        public static readonly string Notify = Path.Combine(State, "notify");
        public static readonly string StartAtLoginDecided = Path.Combine(State, "start-at-login-decided");
        public static readonly string SetupDone = Path.Combine(State, "setup-done");

        public static void EnsureDirectories()
        {
            foreach (var dir in new[] { Home, State, Logs, Cache, Notify })
                Directory.CreateDirectory(dir);
        }
    }

    /// <summary>The few settings the app itself needs, read the way memoreei reads them: the
    /// real environment first, then config.env.</summary>
    static class Settings
    {
        public static string Value(string name)
        {
            var env = Environment.GetEnvironmentVariable(name);
            if (!string.IsNullOrEmpty(env)) return env;
            string found = null;
            try
            {
                foreach (var raw in File.ReadAllLines(Path.Combine(Paths.Home, "config.env")))
                {
                    var line = raw.Trim();
                    if (line.StartsWith("#")) continue;
                    var eq = line.IndexOf('=');
                    if (eq < 0) continue;
                    var key = line.Substring(0, eq).Trim();
                    if (key.StartsWith("export ")) key = key.Substring(7).Trim();
                    if (key != name) continue;
                    var v = line.Substring(eq + 1).Trim();
                    if (v.Length >= 2 && (v[0] == '"' || v[0] == '\'') && v[v.Length - 1] == v[0])
                        v = v.Substring(1, v.Length - 2);
                    found = v.Length == 0 ? null : v;
                }
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
            return found;
        }

        public static int Port => int.TryParse(Value("MEMOREEI_PORT"), out var p) ? p : 3679;
        public static string Host => Value("MEMOREEI_HOST") ?? "0.0.0.0";
    }

    static class AppInfo
    {
        public static readonly string Version =
            Assembly.GetExecutingAssembly().GetCustomAttribute<AssemblyInformationalVersionAttribute>()?
                .InformationalVersion?.Split('+')[0] ?? "?";
        public const string ReleasesApi = "https://api.github.com/repos/CalebChristiansen/Memoreei/releases/latest";
    }

    /// <summary>%LOCALAPPDATA%\Memoreei\Logs\memoreei.log: the server's output and the app's
    /// own lines, in one file.</summary>
    static class Log
    {
        static readonly object Gate = new object();

        public static void Write(string text)
        {
            lock (Gate)
            {
                try
                {
                    Directory.CreateDirectory(Paths.Logs);
                    File.AppendAllText(Paths.ServerLog, text + "\r\n", new UTF8Encoding(false));
                }
                catch (IOException) { }
                catch (UnauthorizedAccessException) { }
            }
        }

        public static void App(string message) =>
            Write($"{DateTime.Now:yyyy-MM-dd HH:mm:ss} [app] {message}");

        /// <summary>Keep one previous log, and start afresh past 10 MB.</summary>
        public static void RotateIfLarge()
        {
            lock (Gate)
            {
                try
                {
                    var info = new FileInfo(Paths.ServerLog);
                    if (!info.Exists || info.Length < 10_000_000) return;
                    var old = Paths.ServerLog + ".1";
                    if (File.Exists(old)) File.Delete(old);
                    File.Move(Paths.ServerLog, old);
                }
                catch (IOException) { }
                catch (UnauthorizedAccessException) { }
            }
        }
    }
}
