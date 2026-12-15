using System;
using System.Drawing;
using System.Windows.Forms;

namespace Memoreei
{
    /// <summary>The first start's one window: what Memoreei is doing in the notification area,
    /// that Windows Firewall is about to ask about "Memoreei Server", and Start at login.
    /// Until it's closed the server listens on this computer only, so the firewall's question
    /// comes after this explanation and not before it. (The Mac's setup is longer: it also
    /// has Full Disk Access to ask for. Windows has no such thing to grant.)</summary>
    sealed class Welcome : Form
    {
        public static readonly Color Teal = Color.FromArgb(0x17, 0x70, 0x6A);
        public static readonly Color Cream = Color.FromArgb(0xFB, 0xF3, 0xE4);
        public static readonly Color DeepTeal = Color.FromArgb(0x0E, 0x3B, 0x38);

        readonly CheckBox startAtLogin;

        public bool StartAtLogin => startAtLogin.Checked;

        public Welcome(Icon icon)
        {
            Text = "Welcome to Memoreei";
            Icon = icon;
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = MinimizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            AutoScaleMode = AutoScaleMode.Dpi;
            AutoScaleDimensions = new SizeF(96F, 96F);
            BackColor = Cream;
            ForeColor = DeepTeal;
            Font = new Font("Segoe UI", 10F);
            ClientSize = new Size(600, 400);
            ShowInTaskbar = true;
            TopMost = true;

            var picture = new PictureBox
            {
                Image = new Icon(icon, 64, 64).ToBitmap(),
                SizeMode = PictureBoxSizeMode.Zoom,
                Location = new Point(28, 28),
                Size = new Size(64, 64),
            };
            var title = new Label
            {
                Text = "Memoreei is running",
                Font = new Font("Segoe UI Semibold", 16F),
                ForeColor = Teal,
                AutoSize = true,
                Location = new Point(110, 30),
            };
            var body = new Label
            {
                Text =
                    "It lives in the notification area, by the clock: its menu opens the dashboard, where you " +
                    "choose what to read and which chatbots may search it.\n\n" +
                    "Next, Windows will ask whether “Memoreei Server” may communicate on your networks. " +
                    "Allow it on private networks if you want your phone or another computer at home to reach " +
                    "Memoreei. Memoreei Cloud and this computer's own apps work either way, so “Cancel” is " +
                    "a fine answer too.",
                Location = new Point(110, 72),
                Size = new Size(460, 200),
            };
            startAtLogin = new CheckBox
            {
                Text = "Start Memoreei when I sign in to Windows",
                Checked = !Startup.Decided || Startup.IsOn,
                AutoSize = true,
                Location = new Point(110, 290),
            };
            var go = new Button
            {
                Text = "Continue",
                DialogResult = DialogResult.OK,
                BackColor = Teal,
                ForeColor = Color.White,
                FlatStyle = FlatStyle.Flat,
                Size = new Size(140, 38),
                Location = new Point(430, 336),
            };
            go.FlatAppearance.BorderSize = 0;
            // DialogResult closes a form only when it was shown with ShowDialog. This one is
            // shown with Show (the tray's message loop has to keep running behind it), so the
            // button closes it itself.
            go.Click += (s, e) => Close();
            AcceptButton = go;
            Controls.AddRange(new Control[] { picture, title, body, startAtLogin, go });
        }
    }
}
