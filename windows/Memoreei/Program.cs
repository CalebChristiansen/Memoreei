using System;
using System.Linq;
using System.Threading;
using System.Windows.Forms;

namespace Memoreei
{
    static class Program
    {
        /// <summary>One copy runs at a time. A second copy, opened from the Start menu while
        /// the first runs in the tray, wakes the first (which opens the dashboard) and leaves.
        /// The installer closes the running copy by the same mutex before it updates.</summary>
        [STAThread]
        static void Main(string[] args)
        {
            var atLogin = args.Contains("--login");
            using (var mutex = new Mutex(true, @"Local\Memoreei.Tray", out var first))
            using (var show = new EventWaitHandle(false, EventResetMode.AutoReset, @"Local\Memoreei.Show"))
            {
                if (!first)
                {
                    if (!atLogin) show.Set();
                    return;
                }
                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);
                // Before anything is built: the server's events come back to this thread.
                SynchronizationContext.SetSynchronizationContext(new WindowsFormsSynchronizationContext());
                Application.ThreadException += (s, e) => Log.App("error: " + e.Exception);
                AppDomain.CurrentDomain.UnhandledException += (s, e) => Log.App("fatal: " + e.ExceptionObject);
                Application.Run(new TrayApp(atLogin, show));
                GC.KeepAlive(mutex);
            }
        }
    }
}
