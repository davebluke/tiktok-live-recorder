using System;
using System.Drawing;
using System.Windows.Forms;

namespace TikTokRecorderGui.Controls
{
    /// <summary>
    /// Custom control to display a live model card with snapshot.
    /// </summary>
    public partial class LiveModelCard : UserControl
    {
        private string _username = "";
        private string _state = "WAITING";
        private bool _isLive = false;
        private bool _isRecording = false;
        private int _viewerCount = 0;
        private string _title = "";
        private int _pendingUploads = 0;
        private bool _hasLiveSnapshot = false;
        private ToolTip _cardToolTip = new ToolTip();

        public LiveModelCard()
        {
            InitializeComponent();
            SetRoundedCorners();
        }

        /// <summary>
        /// Gets whether this card currently displays a real live snapshot (rather than an initials placeholder).
        /// </summary>
        public bool HasLiveSnapshot
        {
            get { return _hasLiveSnapshot; }
        }

        /// <summary>
        /// Gets or sets the number of pending Telegram uploads.
        /// Displays a small blue number indicator badge on the thumbnail.
        /// </summary>
        public int PendingUploads
        {
            get { return _pendingUploads; }
            set
            {
                _pendingUploads = value;
                UpdatePendingUploadsDisplay();
            }
        }

        /// <summary>
        /// Gets or sets the TikTok username.
        /// </summary>
        public string Username
        {
            get => _username;
            set
            {
                _username = value;
                lblUsername.Text = value;
            }
        }

        /// <summary>
        /// Gets or sets the recorder state.
        /// </summary>
        public string State
        {
            get => _state;
            set
            {
                _state = value;
                UpdateStatusDisplay();
            }
        }

        /// <summary>
        /// Gets or sets whether the user is currently live.
        /// </summary>
        public bool IsLive
        {
            get => _isLive;
            set
            {
                _isLive = value;
                UpdateStatusDisplay();
            }
        }

        /// <summary>
        /// Gets or sets whether we are currently recording this user.
        /// </summary>
        public bool IsRecording
        {
            get => _isRecording;
            set
            {
                _isRecording = value;
                UpdateStatusDisplay();
            }
        }

        /// <summary>
        /// Gets or sets the viewer count.
        /// </summary>
        public int ViewerCount
        {
            get => _viewerCount;
            set
            {
                _viewerCount = value;
                lblViewers.Text = $"👁 {FormatViewerCount(value)}";
            }
        }

        /// <summary>
        /// Gets or sets the stream title.
        /// </summary>
        public string Title
        {
            get => _title;
            set
            {
                _title = value;
                this.ToolTip(value);
            }
        }

        /// <summary>
        /// Sets the snapshot image.
        /// </summary>
        public void SetSnapshot(Image image, bool isPlaceholder = false)
        {
            if (image == null)
            {
                Console.WriteLine("[LiveModelCard] SetSnapshot: Image is null for " + _username);
                return;
            }

            if (pictureSnapshot.Image != null && ! ReferenceEquals(pictureSnapshot.Image, image))
            {
                var oldImage = pictureSnapshot.Image;
                pictureSnapshot.Image = null;
                oldImage.Dispose();
            }
            pictureSnapshot.Image = image;
            _hasLiveSnapshot = !isPlaceholder;
            
            // Ensure the picture box is visible and properly rendered
            pictureSnapshot.Visible = true;
            pictureSnapshot.BringToFront();
            if (_pendingUploads > 0)
            {
                lblPendingBadge.BringToFront();
            }
            pictureSnapshot.Invalidate();
            pictureSnapshot.Update();
        }

        /// <summary>
        /// Clears the snapshot image.
        /// </summary>
        public void ClearSnapshot()
        {
            _hasLiveSnapshot = false;
            if (pictureSnapshot.Image != null)
            {
                var oldImage = pictureSnapshot.Image;
                pictureSnapshot.Image = null;
                oldImage.Dispose();
            }
        }

        private void UpdateStatusDisplay()
        {
            // Update status indicator color
            if (_isRecording)
            {
                panelStatusIndicator.BackColor = Color.LimeGreen;
                lblStatus.Text = "🔴 RECORDING";
                lblStatus.ForeColor = Color.LimeGreen;
                // Add yellow border highlight for recording
                panelMain.BackColor = Color.FromArgb(60, 60, 20);
                this.BorderStyle = BorderStyle.None;
                this.Padding = new Padding(3);
                this.BackColor = Color.Gold;
            }
            else if (_isLive)
            {
                panelStatusIndicator.BackColor = Color.Red;
                lblStatus.Text = "🔴 LIVE";
                lblStatus.ForeColor = Color.Red;
                // Reset border for non-recording
                this.Padding = new Padding(0);
                this.BackColor = Color.Transparent;
                panelMain.BackColor = Color.FromArgb(45, 45, 50);
            }
            else
            {
                // Reset border for non-recording
                this.Padding = new Padding(0);
                this.BackColor = Color.Transparent;
                panelMain.BackColor = Color.FromArgb(45, 45, 50);
                
                switch (_state)
                {
                    case "WAITING":
                        panelStatusIndicator.BackColor = Color.Orange;
                        lblStatus.Text = "WAITING";
                        lblStatus.ForeColor = Color.Orange;
                        break;
                    case "STOPPED":
                        panelStatusIndicator.BackColor = Color.Gray;
                        lblStatus.Text = "STOPPED";
                        lblStatus.ForeColor = Color.Gray;
                        break;
                    default:
                        panelStatusIndicator.BackColor = Color.Gray;
                        lblStatus.Text = _state ?? "OFFLINE";
                        lblStatus.ForeColor = Color.Gray;
                        break;
                }
            }

            // Make indicator circular
            MakeCircular(panelStatusIndicator);
        }

        private void SetRoundedCorners()
        {
            // Apply rounded corners to main panel with proper Region disposal
            var oldRegion = panelMain.Region;
            panelMain.Region = CreateRoundedRegion(panelMain.Width, panelMain.Height, 8);
            if (oldRegion != null) oldRegion.Dispose();
        }

        private void MakeCircular(Control control)
        {
            using (var path = new System.Drawing.Drawing2D.GraphicsPath())
            {
                path.AddEllipse(0, 0, control.Width, control.Height);
                var oldRegion = control.Region;
                control.Region = new Region(path);
                if (oldRegion != null) oldRegion.Dispose();
            }
        }

        private Region CreateRoundedRegion(int width, int height, int radius)
        {
            using (var path = new System.Drawing.Drawing2D.GraphicsPath())
            {
                path.AddArc(0, 0, radius * 2, radius * 2, 180, 90);
                path.AddArc(width - radius * 2, 0, radius * 2, radius * 2, 270, 90);
                path.AddArc(width - radius * 2, height - radius * 2, radius * 2, radius * 2, 0, 90);
                path.AddArc(0, height - radius * 2, radius * 2, radius * 2, 90, 90);
                path.CloseFigure();
                return new Region(path);
            }
        }

        private string FormatViewerCount(int count)
        {
            if (count >= 1000000)
                return $"{count / 1000000.0:F1}M";
            if (count >= 1000)
                return $"{count / 1000.0:F1}K";
            return count.ToString();
        }

        private void ToolTip(string text)
        {
            if (_cardToolTip != null && !string.IsNullOrEmpty(text))
            {
                _cardToolTip.SetToolTip(this, text);
                _cardToolTip.SetToolTip(lblUsername, text);
            }
        }

        /// <summary>
        /// Updates the blue pending uploads indicator badge on the thumbnail.
        /// </summary>
        private void UpdatePendingUploadsDisplay()
        {
            if (_pendingUploads > 0)
            {
                lblPendingBadge.Text = _pendingUploads.ToString();
                int badgeWidth = _pendingUploads > 9 ? 24 : 20;
                lblPendingBadge.Size = new Size(badgeWidth, 20);
                lblPendingBadge.Location = new Point(Math.Max(5, pictureSnapshot.Width - badgeWidth - 6), 6);
                
                if (_pendingUploads > 9)
                {
                    var oldR = lblPendingBadge.Region;
                    lblPendingBadge.Region = CreateRoundedRegion(lblPendingBadge.Width, lblPendingBadge.Height, 4);
                    if (oldR != null) oldR.Dispose();
                }
                else
                {
                    MakeCircular(lblPendingBadge);
                }

                lblPendingBadge.Visible = true;
                lblPendingBadge.BringToFront();
                if (_cardToolTip != null)
                {
                    _cardToolTip.SetToolTip(lblPendingBadge, string.Format("{0} pending Telegram upload(s)", _pendingUploads));
                }
            }
            else
            {
                lblPendingBadge.Visible = false;
            }
        }

        /// <summary>
        /// Sets the card size dynamically (maintains same aspect ratio for thumbnails).
        /// Called by MainForm when thumbnail size settings change.
        /// </summary>
        public void SetCardSize(int width, int height)
        {
            this.Size = new Size(width, height);
            // panelMain fills the card (Dock=Fill), so it auto-resizes.
            // panelInfo is docked Bottom with fixed height proportional to card size.
            int infoHeight = Math.Max(50, (int)(height * 0.24));
            panelInfo.Height = infoHeight;
            
            // Refresh rounded corners for new size
            SetRoundedCorners();
            UpdatePendingUploadsDisplay();
            this.Invalidate();
        }

        protected override void OnResize(EventArgs e)
        {
            base.OnResize(e);
            SetRoundedCorners();
        }
    }
}
