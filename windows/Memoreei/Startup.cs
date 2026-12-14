using System.Diagnostics;
using System.IO;
using Microsoft.Win32;

namespace Memoreei
{
    /// <summary>"Start at login": a value under HKCU's Run key naming this exe, with --login
    /// so it starts quietly in the tray. service/_app.py writes the same value when the
    /// dashboard's switch is flipped, and the menu reads it each time it opens, so the two
    /// can't disagree.</summary>
    static class Startup
    {
        const string RunKey = @"Software\Microsoft\Windows\CurrentVersion\Run";
        const string ValueName = "Memoreei";

        static string Command => $"\"{Process.GetCurrentProcess().MainModule.FileName}\" --login";

        public static bool IsOn
        {
            get
            {
                using (var key = Registry.CurrentUser.OpenSubKey(RunKey))
                    return key?.GetValue(ValueName) is string;
            }
        }

        /// <summary>On, but naming another copy of the app (moved, or reinstalled elsewhere).</summary>
        public static bool StartsAnotherCopy
        {
            get
            {
                using (var key = Registry.CurrentUser.OpenSubKey(RunKey))
                    return key?.GetValue(ValueName) is string v && v != Command;
            }
        }

        public static void Set(bool on)
        {
            using (var key = Registry.CurrentUser.CreateSubKey(RunKey))
            {
                if (on) key.SetValue(ValueName, Command, RegistryValueKind.String);
                else if (key.GetValue(ValueName) != null) key.DeleteValue(ValueName);
            }
            MarkDecided();
        }

        public static bool Decided => File.Exists(Paths.StartAtLoginDecided);

        public static void MarkDecided()
        {
            Directory.CreateDirectory(Paths.State);
            File.WriteAllText(Paths.StartAtLoginDecided, "");
        }
    }
}
