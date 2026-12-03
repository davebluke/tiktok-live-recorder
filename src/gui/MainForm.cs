using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Windows.Forms;
using TikTokRecorderGui.Controls;
using TikTokRecorderGui.Models;
using TikTokRecorderGui.Services;

namespace TikTokRecorderGui
{
    public partial class MainForm : Form
    {
        private StatusService _statusService;
        private TikTokApiService _tikTokApi;
        private string _statusDirectory;
        private int _refreshCountdown;
        private int _statusRefreshInterval = 5; // seconds
        private int _snapshotRefreshInterval = 30; // seconds
        private int _defaultTab = 0; // 0 = Status Dashboard, 1 = Live Models
        private bool _showRecordingOnly = false;
        private int _thumbnailSizeIndex = 1; // 0=Small, 1=Medium, 2=Large, 3=XL
        private BackgroundWorker _liveModelsWorker;

        // Track live model cards
        private Dictionary<string, LiveModelCard> _modelCards = new Dictionary<string, LiveModelCard>();

        // Track user's column sort preferences so auto-refresh preserves them
        private string _statusSortColumnName = null;
        private ListSortDirection _statusSortDirection = ListSortDirection.Ascending;
        private string _tgSortColumnName = null;
        private ListSortDirection _tgSortDirection = ListSortDirection.Ascending;

        // Cached GDI fonts to prevent handle exhaustion
        private static readonly Font BoldCellFont = new Font("Segoe UI", 9F, FontStyle.Bold);

        public MainForm()
        {
            InitializeComponent();
            RestoreWindowBounds();
            ApplyDarkTheme();
            InitializeBackgroundWorker();
            InitializeGridSorting();
        }

        private void RestoreWindowBounds()
        {
            try
            {
                var savedSettings = SettingsForm.LoadSettings();
                if (savedSettings != null &&
                    savedSettings["window_x"] != null &&
                    savedSettings["window_y"] != null &&
                    savedSettings["window_width"] != null &&
                    savedSettings["window_height"] != null)
                {
                    int x = (int)savedSettings["window_x"];
                    int y = (int)savedSettings["window_y"];
                    int w = (int)savedSettings["window_width"];
                    int h = (int)savedSettings["window_height"];
                    string stateStr = savedSettings["window_state"] != null ? (string)savedSettings["window_state"] : "Normal";

                    int minW = this.MinimumSize.Width > 0 ? this.MinimumSize.Width : 800;
                    int minH = this.MinimumSize.Height > 0 ? this.MinimumSize.Height : 500;
                    w = Math.Max(w, minW);
                    h = Math.Max(h, minH);

                    Rectangle targetBounds = new Rectangle(x, y, w, h);

                    // Ensure target bounds are visible within at least one active screen's working area
                    bool isVisible = false;
                    foreach (var screen in Screen.AllScreens)
                    {
                        Rectangle intersection = Rectangle.Intersect(screen.WorkingArea, targetBounds);
                        if (intersection.Width >= 120 && intersection.Height >= 60)
                        {
                            isVisible = true;
                            break;
                        }
                    }

                    if (isVisible)
                    {
                        this.StartPosition = FormStartPosition.Manual;
                        this.Bounds = targetBounds;
                    }

                    if (string.Equals(stateStr, "Maximized", StringComparison.OrdinalIgnoreCase))
                    {
                        this.WindowState = FormWindowState.Maximized;
                    }
                }
            }
            catch (Exception ex)
            {
                Console.WriteLine("[MainForm] Error restoring window bounds: " + ex.Message);
            }
        }

        private void InitializeGridSorting()
        {
            dataGridStatus.Sorted += DataGridStatus_Sorted;
            dataGridStatus.SortCompare += DataGridStatus_SortCompare;
            dataGridTelegram.Sorted += DataGridTelegram_Sorted;
            dataGridTelegram.SortCompare += DataGridTelegram_SortCompare;
        }

        private void InitializeBackgroundWorker()
        {
            _liveModelsWorker = new BackgroundWorker();
            _liveModelsWorker.WorkerReportsProgress = true;
            _liveModelsWorker.DoWork += LiveModelsWorker_DoWork;
            _liveModelsWorker.ProgressChanged += LiveModelsWorker_ProgressChanged;
            _liveModelsWorker.RunWorkerCompleted += LiveModelsWorker_RunWorkerCompleted;
        }

        private void MainForm_Load(object sender, EventArgs e)
        {
            // Load persisted settings
            var savedSettings = SettingsForm.LoadSettings();
            if (savedSettings != null)
            {
                _defaultTab = savedSettings["default_tab"] != null ? (int)savedSettings["default_tab"] : 0;
                
                // Restore saved status directory if present
                var savedStatusDir = savedSettings["status_directory"] != null ? (string)savedSettings["status_directory"] : null;
                if (!string.IsNullOrEmpty(savedStatusDir) && System.IO.Directory.Exists(savedStatusDir))
                {
                    _statusDirectory = savedStatusDir;
                }

                // Restore "Only show recording models" checkbox
                if (savedSettings["show_recording_only"] != null)
                {
                    _showRecordingOnly = (bool)savedSettings["show_recording_only"];
                }

                // Restore thumbnail size
                if (savedSettings["thumbnail_size_index"] != null)
                {
                    _thumbnailSizeIndex = (int)savedSettings["thumbnail_size_index"];
                    // Clamp to valid range
                    if (_thumbnailSizeIndex < 0 || _thumbnailSizeIndex >= SettingsForm.ThumbnailPresets.Length)
                        _thumbnailSizeIndex = 1;
                }
            }

            // Default status directory - look in src folder relative to exe or use config
            if (string.IsNullOrEmpty(_statusDirectory))
                _statusDirectory = FindStatusDirectory();
            
            _statusService = new StatusService(_statusDirectory);
            _tikTokApi = new TikTokApiService();

            // Set default combo selection
            cmbRefreshInterval.SelectedIndex = 1; // 30 seconds
            cmbRefreshInterval.SelectedIndexChanged += CmbRefreshInterval_SelectedIndexChanged;

            // Apply restored checkbox state
            chkShowRecordingOnly.Checked = _showRecordingOnly;

            // Apply default tab and listen for user changes
            if (_defaultTab >= 0 && _defaultTab < tabControl.TabCount)
                tabControl.SelectedIndex = _defaultTab;
            tabControl.SelectedIndexChanged += TabControl_SelectedIndexChanged;

            // Start timers
            _refreshCountdown = _statusRefreshInterval;
            refreshTimer.Interval = 1000; // 1 second for countdown
            refreshTimer.Start();

            snapshotTimer.Interval = _snapshotRefreshInterval * 1000;
            snapshotTimer.Start();

            // Initial load
            RefreshStatusGrid();
            RefreshTelegramGrid();
            UpdateDiskSpace();
            LoadLiveModels();
        }

        private string FindStatusDirectory()
        {
            // Try several locations
            var candidates = new[]
            {
                Path.Combine(Application.StartupPath, ".tiktok_status"),
                Path.Combine(Application.StartupPath, "..", ".tiktok_status"),
                Path.Combine(Application.StartupPath, "..", "..", ".tiktok_status"),
                Path.Combine(Application.StartupPath, "..", "..", "..", ".tiktok_status"),  // gui\bin\Debug -> src
                Path.Combine(Environment.CurrentDirectory, ".tiktok_status"),
            };

            foreach (var path in candidates)
            {
                if (Directory.Exists(path))
                    return Path.GetFullPath(path);
            }

            // Default fallback
            return Path.Combine(Application.StartupPath, ".tiktok_status");
        }

        private void ApplyDarkTheme()
        {
            // Apply dark theme to DataGridView (Status)
            dataGridStatus.DefaultCellStyle.BackColor = Color.FromArgb(30, 30, 35);
            dataGridStatus.DefaultCellStyle.ForeColor = Color.White;
            dataGridStatus.DefaultCellStyle.SelectionBackColor = Color.FromArgb(60, 90, 140);
            dataGridStatus.DefaultCellStyle.SelectionForeColor = Color.White;
            dataGridStatus.DefaultCellStyle.Font = new Font("Segoe UI", 9F);

            dataGridStatus.ColumnHeadersDefaultCellStyle.BackColor = Color.FromArgb(45, 45, 55);
            dataGridStatus.ColumnHeadersDefaultCellStyle.ForeColor = Color.LightGray;
            dataGridStatus.ColumnHeadersDefaultCellStyle.Font = new Font("Segoe UI Semibold", 9F, FontStyle.Bold);
            dataGridStatus.ColumnHeadersDefaultCellStyle.Padding = new Padding(5);

            dataGridStatus.AlternatingRowsDefaultCellStyle.BackColor = Color.FromArgb(35, 35, 40);

            // Apply dark theme to DataGridView (Telegram)
            dataGridTelegram.DefaultCellStyle.BackColor = Color.FromArgb(30, 30, 35);
            dataGridTelegram.DefaultCellStyle.ForeColor = Color.White;
            dataGridTelegram.DefaultCellStyle.SelectionBackColor = Color.FromArgb(60, 90, 140);
            dataGridTelegram.DefaultCellStyle.SelectionForeColor = Color.White;
            dataGridTelegram.DefaultCellStyle.Font = new Font("Segoe UI", 9F);

            dataGridTelegram.ColumnHeadersDefaultCellStyle.BackColor = Color.FromArgb(45, 45, 55);
            dataGridTelegram.ColumnHeadersDefaultCellStyle.ForeColor = Color.LightGray;
            dataGridTelegram.ColumnHeadersDefaultCellStyle.Font = new Font("Segoe UI Semibold", 9F, FontStyle.Bold);
            dataGridTelegram.ColumnHeadersDefaultCellStyle.Padding = new Padding(5);

            dataGridTelegram.AlternatingRowsDefaultCellStyle.BackColor = Color.FromArgb(35, 35, 40);
        }

        /// <summary>
        /// Gets the current thumbnail card size based on settings.
        /// </summary>
        private Size GetThumbnailCardSize()
        {
            if (_thumbnailSizeIndex >= 0 && _thumbnailSizeIndex < SettingsForm.ThumbnailPresets.Length)
            {
                var preset = SettingsForm.ThumbnailPresets[_thumbnailSizeIndex];
                return new Size(preset[0], preset[1]);
            }
            return new Size(200, 250); // Medium default
        }

        private void RefreshStatusGrid()
        {
            try
            {
                // Capture sort state before clearing rows
                if (dataGridStatus.SortedColumn != null)
                {
                    _statusSortColumnName = dataGridStatus.SortedColumn.Name;
                    _statusSortDirection = (dataGridStatus.SortOrder == SortOrder.Descending)
                        ? ListSortDirection.Descending
                        : ListSortDirection.Ascending;
                }
                string selectedUser = (dataGridStatus.CurrentRow != null && dataGridStatus.CurrentRow.Cells["colUsername"].Value != null)
                    ? dataGridStatus.CurrentRow.Cells["colUsername"].Value.ToString()
                    : null;
                int scrollIndex = dataGridStatus.FirstDisplayedScrollingRowIndex;

                var statuses = _statusService.GetAllStatuses();
                var summary = _statusService.GetSummary();

                // Update grid
                dataGridStatus.Rows.Clear();

                foreach (var status in statuses)
                {
                    // Skip very stale entries (over 1 hour old)
                    if (status.AgeSeconds > 3600)
                        continue;

                    var rowIndex = dataGridStatus.Rows.Add(
                        status.Username,
                        status.StateDisplay,
                        status.LastOnlineDisplay,
                        status.Resolution ?? "-",
                        status.FileSizeDisplay,
                        Path.GetFileName(status.CurrentFile) ?? "-",
                        status.UptimeDisplay,
                        status.LastHeartbeatDisplay,
                        status.OutputPath ?? "-"
                    );

                    // Color code the state cell and attach status object for sorting
                    var row = dataGridStatus.Rows[rowIndex];
                    row.Tag = status;
                    var stateCell = row.Cells["colState"];

                    switch (status.State)
                    {
                        case "RECORDING":
                            stateCell.Style.ForeColor = Color.LimeGreen;
                            stateCell.Style.Font = BoldCellFont;
                            break;
                        case "WAITING":
                            stateCell.Style.ForeColor = Color.Orange;
                            break;
                        case "STOPPED":
                            stateCell.Style.ForeColor = Color.Gray;
                            break;
                        case "STALE":
                            row.DefaultCellStyle.ForeColor = Color.DarkGray;
                            break;
                    }
                }

                // Restore user's sort order if set
                if (!string.IsNullOrEmpty(_statusSortColumnName) && dataGridStatus.Columns.Contains(_statusSortColumnName))
                {
                    dataGridStatus.Sort(dataGridStatus.Columns[_statusSortColumnName], _statusSortDirection);
                }

                // Restore selected row
                if (!string.IsNullOrEmpty(selectedUser))
                {
                    foreach (DataGridViewRow r in dataGridStatus.Rows)
                    {
                        if (r.Cells["colUsername"].Value != null && r.Cells["colUsername"].Value.ToString() == selectedUser)
                        {
                            r.Selected = true;
                            dataGridStatus.CurrentCell = r.Cells[0];
                            break;
                        }
                    }
                }

                if (scrollIndex >= 0 && scrollIndex < dataGridStatus.RowCount)
                {
                    dataGridStatus.FirstDisplayedScrollingRowIndex = scrollIndex;
                }

                // Update summary
                lblSummary.Text = summary.SummaryText;
                
                // Update disk space
                UpdateDiskSpace();
            }
            catch (Exception ex)
            {
                lblSummary.Text = "Error: " + ex.Message;
            }
        }

        private void LoadLiveModels()
        {
            if (!_liveModelsWorker.IsBusy)
            {
                // Show loading feedback
                lblLiveDiskSpace.Text = "\u23f3 Loading live models...";
                lblLiveDiskSpace.ForeColor = Color.FromArgb(180, 180, 255);
                _liveModelsWorker.RunWorkerAsync();
            }
        }

        private void LiveModelsWorker_DoWork(object sender, DoWorkEventArgs e)
        {
            try
            {
                // Get usernames from status files (on background thread)
                var statuses = _statusService.GetAllStatuses();
                
                // Filter out stale entries (heartbeat > 1 hour old) to avoid
                // wasting API calls on months-old dead entries
                statuses = statuses.Where(s => s.AgeSeconds <= 3600).ToList();
                
                var usernames = statuses
                    .Select(s => s.Username)
                    .Distinct()
                    .ToList();

                Console.WriteLine("[MainForm] LoadLiveModels: Processing " + usernames.Count + " active users");

                var results = new List<ModelCardData>();

                foreach (var username in usernames)
                {
                    var status = statuses.First(s => s.Username == username);
                    var cardData = new ModelCardData
                    {
                        Username = username,
                        State = status.State,
                        IsRecording = status.State == "RECORDING",
                        PendingUploads = status.TelegramPending
                    };

                    // Fetch live info (blocking call on background thread)
                    try
                    {
                        var liveInfo = _tikTokApi.GetLiveInfoAsync(username).Result;
                        cardData.IsLive = liveInfo.IsLive;
                        cardData.ViewerCount = liveInfo.ViewerCount;
                        cardData.Title = liveInfo.Title;

                        // Thumbnail logic: show live thumbnail only for RECORDING models
                        // For offline/waiting models, always show initials
                        if (cardData.IsRecording)
                        {
                            // Try local thumbnail first (captured by Python recorder)
                            var localThumbPath = Path.Combine(_statusDirectory, username + ".jpg");
                            if (File.Exists(localThumbPath))
                            {
                                try
                                {
                                    // Load from file bytes to avoid locking
                                    var bytes = File.ReadAllBytes(localThumbPath);
                                    using (var ms = new MemoryStream(bytes))
                                    {
                                        cardData.Thumbnail = Image.FromStream(ms);
                                        Console.WriteLine("[MainForm] Loaded local thumbnail for " + username);
                                    }
                                }
                                catch (Exception imgEx)
                                {
                                    Console.WriteLine("[MainForm] Error loading local thumbnail: " + imgEx.Message);
                                    cardData.Thumbnail = _tikTokApi.CreatePlaceholderImage(username);
                                }
                            }
                            else
                            {
                                // Fallback: try API thumbnail for recording models
                                cardData.Thumbnail = _tikTokApi.GetUserThumbnail(username, liveInfo.ThumbnailUrl);
                            }
                        }
                        else
                        {
                            // Offline/waiting models always show initials
                            cardData.Thumbnail = _tikTokApi.CreatePlaceholderImage(username);
                        }
                    }
                    catch (Exception ex)
                    {
                        Console.WriteLine("[MainForm] Error fetching live info for " + username + ": " + ex.Message);
                        // Use placeholder when API fails
                        cardData.Thumbnail = _tikTokApi.CreatePlaceholderImage(username);
                    }

                    results.Add(cardData);
                    
                    // Report progress for UI update
                    _liveModelsWorker.ReportProgress(0, cardData);
                }

                e.Result = usernames;
            }
            catch (Exception ex)
            {
                Console.WriteLine("Error in background worker: " + ex.Message);
            }
        }

        private void LiveModelsWorker_ProgressChanged(object sender, ProgressChangedEventArgs e)
        {
            var cardData = e.UserState as ModelCardData;
            if (cardData == null) return;

            UpdateOrCreateModelCard(cardData);
        }

        private void LiveModelsWorker_RunWorkerCompleted(object sender, RunWorkerCompletedEventArgs e)
        {
            if (e.Result is List<string> usernames)
            {
                // Remove cards for users no longer tracked
                var toRemove = _modelCards.Keys.Except(usernames).ToList();
                foreach (var username in toRemove)
                {
                    LiveModelCard card;
                    if (_modelCards.TryGetValue(username, out card))
                    {
                        flowLayoutModels.Controls.Remove(card);
                        card.Dispose();
                        _modelCards.Remove(username);
                    }
                }
            }

            // Update status feedback
            int visibleCount = _modelCards.Count;
            if (visibleCount == 0)
            {
                lblLiveDiskSpace.Text = "\u26a0 No active models found (no recent heartbeats)";
                lblLiveDiskSpace.ForeColor = Color.Orange;
            }
            else
            {
                // Restore normal disk space display
                UpdateDiskSpace();
            }
        }

        private void UpdateOrCreateModelCard(ModelCardData data)
        {
            LiveModelCard card;

            if (!_modelCards.TryGetValue(data.Username, out card))
            {
                // Create new card with configured thumbnail size
                card = new LiveModelCard();
                card.Username = data.Username;
                var cardSize = GetThumbnailCardSize();
                card.SetCardSize(cardSize.Width, cardSize.Height);
                _modelCards[data.Username] = card;
                flowLayoutModels.Controls.Add(card);
            }

            // Update card info
            card.State = data.State;
            card.IsRecording = data.IsRecording;
            card.IsLive = data.IsLive;
            card.ViewerCount = data.ViewerCount;
            card.Title = data.Title;
            card.PendingUploads = data.PendingUploads;

            if (data.Thumbnail != null)
            {
                card.SetSnapshot(data.Thumbnail);
            }

            // Apply filter
            ApplyRecordingFilter(card);
        }

        private void refreshTimer_Tick(object sender, EventArgs e)
        {
            _refreshCountdown--;

            if (_refreshCountdown <= 0)
            {
                RefreshStatusGrid();
                RefreshTelegramGrid();
                UpdateCardsPendingUploads();
                _refreshCountdown = _statusRefreshInterval;
            }

            lblRefreshStatus.Text = "Auto-refresh in " + _refreshCountdown + "s";
            lblTelegramRefreshStatus.Text = "Auto-refresh in " + _refreshCountdown + "s";
        }

        private void UpdateCardsPendingUploads()
        {
            try
            {
                var statuses = _statusService.GetAllStatuses();
                foreach (var status in statuses)
                {
                    LiveModelCard card;
                    if (_modelCards.TryGetValue(status.Username, out card))
                    {
                        card.PendingUploads = status.TelegramPending;
                    }
                }
            }
            catch (Exception ex)
            {
                Console.WriteLine("[MainForm] Error updating pending uploads: " + ex.Message);
            }
        }

        private void RefreshTelegramGrid()
        {
            try
            {
                // Capture sort state before clearing rows
                if (dataGridTelegram.SortedColumn != null)
                {
                    _tgSortColumnName = dataGridTelegram.SortedColumn.Name;
                    _tgSortDirection = (dataGridTelegram.SortOrder == SortOrder.Descending)
                        ? ListSortDirection.Descending
                        : ListSortDirection.Ascending;
                }
                string selectedUser = (dataGridTelegram.CurrentRow != null && dataGridTelegram.CurrentRow.Cells["colTgUsername"].Value != null)
                    ? dataGridTelegram.CurrentRow.Cells["colTgUsername"].Value.ToString()
                    : null;
                int scrollIndex = dataGridTelegram.FirstDisplayedScrollingRowIndex;

                var statuses = _statusService.GetAllStatuses();
                dataGridTelegram.Rows.Clear();

                int activeCount = 0;
                int queuedCount = 0;
                int totalUploaded = 0;
                double totalMb = 0;

                foreach (var status in statuses)
                {
                    // Skip stale entries (over 1 hour old)
                    if (status.AgeSeconds > 3600)
                        continue;

                    // Filter by active/queued if checkbox checked
                    bool isActiveOrQueued = (status.TelegramStatus == "UPLOADING" || status.TelegramStatus == "QUEUED" || status.TelegramPending > 0);
                    if (chkOnlyActiveUploads.Checked && !isActiveOrQueued)
                        continue;

                    if (status.TelegramStatus == "UPLOADING")
                        activeCount++;
                    else if (status.TelegramStatus == "QUEUED" || status.TelegramPending > 0)
                        queuedCount += status.TelegramPending;

                    totalUploaded += status.TelegramUploadedCount;
                    totalMb += status.TelegramUploadedMb;

                    var rowIndex = dataGridTelegram.Rows.Add(
                        status.Username,
                        status.TelegramStatusDisplay,
                        status.TelegramPending,
                        string.IsNullOrEmpty(status.TelegramCurrentFile) ? "-" : Path.GetFileName(status.TelegramCurrentFile),
                        status.TelegramCurrentFileSizeDisplay,
                        status.TelegramProgressDisplay,
                        status.TelegramUploadedDisplay,
                        status.TelegramLastUploadDisplay,
                        status.Pid > 0 ? status.Pid.ToString() : "-"
                    );

                    var row = dataGridTelegram.Rows[rowIndex];
                    row.Tag = status;
                    var statusCell = row.Cells["colTgStatus"];
                    var sizeCell = row.Cells["colTgCurrentFileSize"];
                    var progressCell = row.Cells["colTgProgress"];

                    switch (status.TelegramStatus)
                    {
                        case "UPLOADING":
                            statusCell.Style.ForeColor = Color.FromArgb(80, 200, 120);
                            statusCell.Style.Font = BoldCellFont;
                            sizeCell.Style.ForeColor = Color.FromArgb(140, 220, 255);
                            sizeCell.Style.Font = BoldCellFont;
                            progressCell.Style.ForeColor = Color.FromArgb(0, 170, 255);
                            progressCell.Style.Font = BoldCellFont;
                            break;
                        case "QUEUED":
                            statusCell.Style.ForeColor = Color.FromArgb(255, 180, 50);
                            break;
                        case "COMPLETED":
                            statusCell.Style.ForeColor = Color.FromArgb(120, 220, 160);
                            break;
                        case "ERROR":
                            statusCell.Style.ForeColor = Color.FromArgb(255, 90, 90);
                            statusCell.Style.Font = BoldCellFont;
                            break;
                        case "DISABLED":
                            statusCell.Style.ForeColor = Color.Gray;
                            break;
                        default:
                            statusCell.Style.ForeColor = Color.LightGray;
                            break;
                    }
                }

                // Restore user's sort order if set
                if (!string.IsNullOrEmpty(_tgSortColumnName) && dataGridTelegram.Columns.Contains(_tgSortColumnName))
                {
                    dataGridTelegram.Sort(dataGridTelegram.Columns[_tgSortColumnName], _tgSortDirection);
                }

                // Restore selected row
                if (!string.IsNullOrEmpty(selectedUser))
                {
                    foreach (DataGridViewRow r in dataGridTelegram.Rows)
                    {
                        if (r.Cells["colTgUsername"].Value != null && r.Cells["colTgUsername"].Value.ToString() == selectedUser)
                        {
                            r.Selected = true;
                            dataGridTelegram.CurrentCell = r.Cells[0];
                            break;
                        }
                    }
                }

                if (scrollIndex >= 0 && scrollIndex < dataGridTelegram.RowCount)
                {
                    dataGridTelegram.FirstDisplayedScrollingRowIndex = scrollIndex;
                }

                lblTelegramSummary.Text = string.Format("Active: {0} | Queued: {1} | Total Uploaded: {2} ({3:F1} MB)",
                    activeCount, queuedCount, totalUploaded, totalMb);
            }
            catch (Exception ex)
            {
                lblTelegramSummary.Text = "Error: " + ex.Message;
            }
        }

        private void snapshotTimer_Tick(object sender, EventArgs e)
        {
            if (tabControl.SelectedTab == tabLiveModels)
            {
                LoadLiveModels();
            }
        }

        private void CmbRefreshInterval_SelectedIndexChanged(object sender, EventArgs e)
        {
            switch (cmbRefreshInterval.SelectedIndex)
            {
                case 0: _snapshotRefreshInterval = 15; break;
                case 1: _snapshotRefreshInterval = 30; break;
                case 2: _snapshotRefreshInterval = 60; break;
                case 3: _snapshotRefreshInterval = 120; break;
                case 4:
                    snapshotTimer.Stop();
                    return;
            }

            snapshotTimer.Interval = _snapshotRefreshInterval * 1000;
            snapshotTimer.Start();
        }

        private void btnRefreshNow_Click(object sender, EventArgs e)
        {
            LoadLiveModels();
        }

        private void chkShowRecordingOnly_CheckedChanged(object sender, EventArgs e)
        {
            _showRecordingOnly = chkShowRecordingOnly.Checked;

            // Apply filter to all existing cards
            foreach (var card in _modelCards.Values)
            {
                ApplyRecordingFilter(card);
            }

            // Persist the checkbox state immediately
            SaveCurrentSettings();
        }

        private void ApplyRecordingFilter(LiveModelCard card)
        {
            if (chkShowRecordingOnly.Checked)
            {
                // Only show recording models
                card.Visible = card.IsRecording;
            }
            else
            {
                // Show all models
                card.Visible = true;
            }
        }

        private void btnSettings_Click(object sender, EventArgs e)
        {
            using (var settingsForm = new SettingsForm(
                _statusDirectory, _statusRefreshInterval, _defaultTab,
                _showRecordingOnly, _thumbnailSizeIndex))
            {
                if (settingsForm.ShowDialog() == DialogResult.OK)
                {
                    _statusDirectory = settingsForm.StatusDirectory;
                    _statusRefreshInterval = settingsForm.RefreshInterval;
                    _defaultTab = settingsForm.DefaultTab;
                    _showRecordingOnly = settingsForm.ShowRecordingOnly;

                    // Apply checkbox state from settings
                    chkShowRecordingOnly.Checked = _showRecordingOnly;

                    // Check if thumbnail size changed
                    bool thumbnailSizeChanged = (_thumbnailSizeIndex != settingsForm.ThumbnailSizeIndex);
                    _thumbnailSizeIndex = settingsForm.ThumbnailSizeIndex;

                    _statusService = new StatusService(_statusDirectory);
                    RefreshStatusGrid();

                    // If thumbnail size changed, resize all existing cards
                    if (thumbnailSizeChanged)
                    {
                        ApplyThumbnailSizeToAllCards();
                    }
                }
            }
        }

        /// <summary>
        /// Applies the current thumbnail size preset to all existing model cards.
        /// </summary>
        private void ApplyThumbnailSizeToAllCards()
        {
            var cardSize = GetThumbnailCardSize();
            foreach (var card in _modelCards.Values)
            {
                card.SetCardSize(cardSize.Width, cardSize.Height);
            }
            flowLayoutModels.PerformLayout();
        }

        /// <summary>
        /// Saves the current in-memory settings to disk.
        /// Called when checkbox changes to persist immediately.
        /// </summary>
        private void SaveCurrentSettings()
        {
            SettingsForm.SaveSettings(
                _statusDirectory ?? "",
                _statusRefreshInterval,
                _defaultTab,
                _showRecordingOnly,
                _thumbnailSizeIndex
            );
        }

        private void DataGridStatus_Sorted(object sender, EventArgs e)
        {
            if (dataGridStatus.SortedColumn != null)
            {
                _statusSortColumnName = dataGridStatus.SortedColumn.Name;
                _statusSortDirection = (dataGridStatus.SortOrder == SortOrder.Descending)
                    ? ListSortDirection.Descending
                    : ListSortDirection.Ascending;
            }
        }

        private void DataGridStatus_SortCompare(object sender, DataGridViewSortCompareEventArgs e)
        {
            var row1 = dataGridStatus.Rows[e.RowIndex1];
            var row2 = dataGridStatus.Rows[e.RowIndex2];
            var s1 = row1.Tag as RecorderStatus;
            var s2 = row2.Tag as RecorderStatus;

            if (e.Column.Name == "colFileSize")
            {
                double sz1 = s1 != null ? s1.FileSizeMb : 0.0;
                double sz2 = s2 != null ? s2.FileSizeMb : 0.0;
                e.SortResult = sz1.CompareTo(sz2);
                e.Handled = true;
            }
            else if (e.Column.Name == "colUptime")
            {
                DateTime d1 = s1 != null ? s1.StartedAt : DateTime.MinValue;
                DateTime d2 = s2 != null ? s2.StartedAt : DateTime.MinValue;
                e.SortResult = d1.CompareTo(d2);
                e.Handled = true;
            }
            else if (e.Column.Name == "colLastHeartbeat")
            {
                DateTime d1 = s1 != null ? s1.LastHeartbeat : DateTime.MinValue;
                DateTime d2 = s2 != null ? s2.LastHeartbeat : DateTime.MinValue;
                e.SortResult = d1.CompareTo(d2);
                e.Handled = true;
            }
            else if (e.Column.Name == "colLastOnline")
            {
                DateTime d1 = s1 != null && s1.LastOnline.HasValue ? s1.LastOnline.Value : DateTime.MinValue;
                DateTime d2 = s2 != null && s2.LastOnline.HasValue ? s2.LastOnline.Value : DateTime.MinValue;
                e.SortResult = d1.CompareTo(d2);
                e.Handled = true;
            }
            else
            {
                string str1 = e.CellValue1 != null ? e.CellValue1.ToString() : "";
                string str2 = e.CellValue2 != null ? e.CellValue2.ToString() : "";
                e.SortResult = string.Compare(str1, str2, StringComparison.OrdinalIgnoreCase);
                e.Handled = true;
            }
        }

        private void DataGridTelegram_Sorted(object sender, EventArgs e)
        {
            if (dataGridTelegram.SortedColumn != null)
            {
                _tgSortColumnName = dataGridTelegram.SortedColumn.Name;
                _tgSortDirection = (dataGridTelegram.SortOrder == SortOrder.Descending)
                    ? ListSortDirection.Descending
                    : ListSortDirection.Ascending;
            }
        }

        private void DataGridTelegram_SortCompare(object sender, DataGridViewSortCompareEventArgs e)
        {
            var row1 = dataGridTelegram.Rows[e.RowIndex1];
            var row2 = dataGridTelegram.Rows[e.RowIndex2];
            var s1 = row1.Tag as RecorderStatus;
            var s2 = row2.Tag as RecorderStatus;

            if (e.Column.Name == "colTgPending")
            {
                int p1 = s1 != null ? s1.TelegramPending : 0;
                int p2 = s2 != null ? s2.TelegramPending : 0;
                e.SortResult = p1.CompareTo(p2);
                e.Handled = true;
            }
            else if (e.Column.Name == "colTgCurrentFileSize")
            {
                double sz1 = (s1 != null && s1.TelegramStatus == "UPLOADING") ? s1.TelegramCurrentFileMb : 0.0;
                double sz2 = (s2 != null && s2.TelegramStatus == "UPLOADING") ? s2.TelegramCurrentFileMb : 0.0;
                e.SortResult = sz1.CompareTo(sz2);
                e.Handled = true;
            }
            else if (e.Column.Name == "colTgProgress")
            {
                int p1 = s1 != null ? s1.TelegramProgressPct : 0;
                int p2 = s2 != null ? s2.TelegramProgressPct : 0;
                e.SortResult = p1.CompareTo(p2);
                e.Handled = true;
            }
            else if (e.Column.Name == "colTgUploaded")
            {
                int u1 = s1 != null ? s1.TelegramUploadedCount : 0;
                int u2 = s2 != null ? s2.TelegramUploadedCount : 0;
                e.SortResult = u1.CompareTo(u2);
                e.Handled = true;
            }
            else if (e.Column.Name == "colTgPid")
            {
                int pid1 = s1 != null ? s1.Pid : 0;
                int pid2 = s2 != null ? s2.Pid : 0;
                e.SortResult = pid1.CompareTo(pid2);
                e.Handled = true;
            }
            else if (e.Column.Name == "colTgLastUpload")
            {
                DateTime d1 = s1 != null && s1.TelegramLastUpload.HasValue ? s1.TelegramLastUpload.Value : DateTime.MinValue;
                DateTime d2 = s2 != null && s2.TelegramLastUpload.HasValue ? s2.TelegramLastUpload.Value : DateTime.MinValue;
                e.SortResult = d1.CompareTo(d2);
                e.Handled = true;
            }
            else
            {
                string str1 = e.CellValue1 != null ? e.CellValue1.ToString() : "";
                string str2 = e.CellValue2 != null ? e.CellValue2.ToString() : "";
                e.SortResult = string.Compare(str1, str2, StringComparison.OrdinalIgnoreCase);
                e.Handled = true;
            }
        }

        private void btnRefreshTelegram_Click(object sender, EventArgs e)
        {
            RefreshTelegramGrid();
            UpdateDiskSpace();
        }

        private void chkOnlyActiveUploads_CheckedChanged(object sender, EventArgs e)
        {
            RefreshTelegramGrid();
        }

        private void TabControl_SelectedIndexChanged(object sender, EventArgs e)
        {
            _defaultTab = tabControl.SelectedIndex;
            SettingsForm.SaveDefaultTab(_defaultTab);
        }

        protected override void OnFormClosing(FormClosingEventArgs e)
        {
            SaveWindowBounds();
            SettingsForm.SaveDefaultTab(tabControl.SelectedIndex);
            base.OnFormClosing(e);
            if (_tikTokApi != null) _tikTokApi.Dispose();
        }

        private void SaveWindowBounds()
        {
            try
            {
                Rectangle bounds;
                FormWindowState state = this.WindowState;

                if (state == FormWindowState.Normal)
                {
                    bounds = this.Bounds;
                }
                else
                {
                    bounds = this.RestoreBounds;
                    if (bounds.Width <= 0 || bounds.Height <= 0)
                    {
                        bounds = new Rectangle(this.Location, this.Size);
                    }
                }

                if (bounds.Width < 800 || bounds.Height < 500)
                {
                    bounds = new Rectangle(bounds.X, bounds.Y, Math.Max(bounds.Width, 800), Math.Max(bounds.Height, 500));
                }

                // If closed while minimized, record as Normal so next launch is visible
                if (state == FormWindowState.Minimized)
                {
                    state = FormWindowState.Normal;
                }

                SettingsForm.SaveWindowBounds(bounds, state);
            }
            catch (Exception ex)
            {
                Console.WriteLine("[MainForm] Error saving window bounds: " + ex.Message);
            }
        }

        /// <summary>
        /// Updates the disk space display in the footer.
        /// </summary>
        private void UpdateDiskSpace()
        {
            try
            {
                // Try to get the output path from first active status to determine which drive to check
                string driveLetter = "C";
                var statuses = _statusService.GetAllStatuses();
                foreach (var status in statuses)
                {
                    if (!string.IsNullOrEmpty(status.OutputPath) && status.OutputPath.Length >= 2 && status.OutputPath[1] == ':')
                    {
                        driveLetter = status.OutputPath.Substring(0, 1).ToUpper();
                        break;
                    }
                }

                var driveInfo = new DriveInfo(driveLetter);
                if (driveInfo.IsReady)
                {
                    var freeGb = driveInfo.AvailableFreeSpace / (1024.0 * 1024.0 * 1024.0);
                    var totalGb = driveInfo.TotalSize / (1024.0 * 1024.0 * 1024.0);
                    
                    // Choose color based on free space
                    Color diskColor;
                    if (freeGb < 10)
                        diskColor = Color.OrangeRed;
                    else if (freeGb < 50)
                        diskColor = Color.Orange;
                    else
                        diskColor = Color.FromArgb(100, 200, 150);

                    var diskText = string.Format("\ud83d\udcbe {0}: Free {1:F1} GB / {2:F0} GB", driveLetter, freeGb, totalGb);

                    // Update all tab labels
                    lblDiskSpace.ForeColor = diskColor;
                    lblDiskSpace.Text = diskText;
                    lblLiveDiskSpace.ForeColor = diskColor;
                    lblLiveDiskSpace.Text = diskText;
                    lblTelegramDiskSpace.ForeColor = diskColor;
                    lblTelegramDiskSpace.Text = diskText;
                }
                else
                {
                    lblDiskSpace.Text = "\ud83d\udcbe Drive not ready";
                    lblLiveDiskSpace.Text = "\ud83d\udcbe Drive not ready";
                    lblTelegramDiskSpace.Text = "\ud83d\udcbe Drive not ready";
                }
            }
            catch (Exception)
            {
                lblDiskSpace.Text = "\ud83d\udcbe --";
                lblLiveDiskSpace.Text = "\ud83d\udcbe --";
                lblTelegramDiskSpace.Text = "\ud83d\udcbe --";
            }
        }
    }

    /// <summary>
    /// Data class for passing model card info between threads.
    /// </summary>
    internal class ModelCardData
    {
        public string Username { get; set; }
        public string State { get; set; }
        public bool IsRecording { get; set; }
        public bool IsLive { get; set; }
        public int ViewerCount { get; set; }
        public string Title { get; set; }
        public Image Thumbnail { get; set; }
        public int PendingUploads { get; set; }
    }
}
