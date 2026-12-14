using System;
using System.Collections.Generic;
using System.Linq;
using System.Net;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;

namespace Memoreei
{
    /// <summary>"Update to x…": the project's latest GitHub release, checked once a day. It only
    /// ever tells, as the Mac app does; the installer does the updating.</summary>
    sealed class Updates
    {
        public sealed class Release { public string Version; public string Page; }

        public Release Available { get; private set; }
        public event Action Changed;
        readonly SynchronizationContext ui = SynchronizationContext.Current ?? new SynchronizationContext();
        System.Threading.Timer timer;

        public void Start()
        {
            timer = new System.Threading.Timer(_ => Check(), null, TimeSpan.FromSeconds(20), TimeSpan.FromHours(24));
        }

        void Check()
        {
            try
            {
                ServicePointManager.SecurityProtocol |= SecurityProtocolType.Tls12;
                using (var client = new WebClient())
                {
                    client.Headers[HttpRequestHeader.Accept] = "application/vnd.github+json";
                    client.Headers[HttpRequestHeader.UserAgent] = "Memoreei/" + AppInfo.Version;
                    var json = client.DownloadString(AppInfo.ReleasesApi);
                    var tag = Field(json, "tag_name");
                    var page = Field(json, "html_url");
                    if (tag == null || page == null) return;
                    var version = tag.StartsWith("v") ? tag.Substring(1) : tag;
                    var release = IsNewer(version, AppInfo.Version) ? new Release { Version = version, Page = page } : null;
                    ui.Post(_ => { Available = release; Changed?.Invoke(); }, null);
                }
            }
            catch (Exception ex) when (ex is WebException || ex is InvalidOperationException) { }
        }

        static string Field(string json, string name)
        {
            var m = Regex.Match(json, "\"" + name + "\"\\s*:\\s*\"((?:[^\"\\\\]|\\\\.)*)\"");
            return m.Success ? Regex.Unescape(m.Groups[1].Value) : null;
        }

        /// <summary>Just enough of PEP 440 for memoreei's own versions: 0.3.0, 0.3.0rc2, 0.3.1a1.</summary>
        public static int[] Key(string v)
        {
            var release = new string(v.TakeWhile(c => char.IsDigit(c) || c == '.').ToArray());
            var numbers = release.Split(new[] { '.' }, StringSplitOptions.RemoveEmptyEntries)
                .Select(s => int.TryParse(s, out var n) ? n : 0).ToList();
            while (numbers.Count < 3) numbers.Add(0);
            var rest = v.Substring(release.Length);
            var pre = new List<int> { int.MaxValue, 0 };  // a final release sorts after its pre-releases
            foreach (var (tag, rank) in new[] { ("rc", 3), ("b", 2), ("a", 1) })
            {
                if (!rest.StartsWith(tag)) continue;
                int.TryParse(rest.Substring(tag.Length), out var n);
                pre = new List<int> { rank, n };
                break;
            }
            return numbers.Concat(pre).ToArray();
        }

        public static bool IsNewer(string a, string b)
        {
            var ka = Key(a); var kb = Key(b);
            for (var i = 0; i < Math.Min(ka.Length, kb.Length); i++)
                if (ka[i] != kb[i]) return ka[i] > kb[i];
            return ka.Length > kb.Length;
        }
    }
}
