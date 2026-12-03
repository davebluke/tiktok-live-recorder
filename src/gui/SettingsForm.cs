using System;
using System.Drawing;
using System.IO;
using System.Windows.Forms;
using Newtonsoft.Json.Linq;

namespace TikTokRecorderGui
{
    /// <summary>
    /// Settings dialog for configuring the monitor application.
    /// </summary>
    public partial class SettingsForm : Form
    {
        public string StatusDirectory { get; private set; }
        public int RefreshInterval { get; private set; }
        public int DefaultTab { get; private set; }
        public bool ShowRecordingOnly { get; private set; }
        public int ThumbnailSizeIndex { get; private set; }

        /// <summary>
        /// Thumbnail size presets (width x height) maintaining ~4:5 aspect ratio.
        /// </summary>
        public static readonly int[][] ThumbnailPresets = new int[][]
        {
            new int[] { 150, 190 },  // Small
            new int[] { 200, 250 },  // Medium (default)
            new int[] { 280, 350 },  // Large
            new int[] { 360, 450 },  // Extra Large
        };

        private static string SettingsFilePath
        {
            get
            {
                try
                {
                    string asmPath = typeof(SettingsForm).Assembly.Location;
                    if (!string.IsNullOrEmpty(asmPath))
                    {
                        string dir = Path.GetDirectoryName(asmPath);
                        if (!string.IsNullOrEmpty(dir))
                            return Path.Combine(dir, "gui_settings.json");
                    }
                }
                catch { }

                return Path.Combine(Application.StartupPath, "gui_settings.json");
            }
        }

        public SettingsForm(string currentStatusDir, int currentRefreshInterval, int currentDefaultTab,
                            bool currentShowRecordingOnly, int currentThumbnailSizeIndex)
        {
            InitializeComponent();
            
            StatusDirectory = currentStatusDir;
            RefreshInterval = currentRefreshInterval;
            DefaultTab = currentDefaultTab;
            ShowRecordingOnly = currentShowRecordingOnly;
            ThumbnailSizeIndex = currentThumbnailSizeIndex;
            
            txtStatusDir.Text = currentStatusDir;
            numRefreshInterval.Value = currentRefreshInterval;
            cmbDefaultTab.SelectedIndex = (currentDefaultTab >= 0 && currentDefaultTab < cmbDefaultTab.Items.Count) ? currentDefaultTab : 0;
            chkShowRecordingOnly.Checked = currentShowRecordingOnly;
            cmbThumbnailSize.SelectedIndex = Math.Min(currentThumbnailSizeIndex, cmbThumbnailSize.Items.Count - 1);

            UpdateThumbnailPreview();
        }

        private void btnBrowse_Click(object sender, EventArgs e)
        {
            using (var dialog = new FolderBrowserDialog())
            {
                dialog.Description = "Select the .tiktok_status directory";
                dialog.SelectedPath = txtStatusDir.Text;
                dialog.ShowNewFolderButton = false;

                if (dialog.ShowDialog() == DialogResult.OK)
                {
                    txtStatusDir.Text = dialog.SelectedPath;
                }
            }
        }

        private void cmbThumbnailSize_SelectedIndexChanged(object sender, EventArgs e)
        {
            UpdateThumbnailPreview();
        }

        private void UpdateThumbnailPreview()
        {
            int idx = cmbThumbnailSize.SelectedIndex;
            if (idx >= 0 && idx < ThumbnailPresets.Length)
            {
                lblThumbnailPreview.Text = string.Format("{0} \u00d7 {1} px", ThumbnailPresets[idx][0], ThumbnailPresets[idx][1]);
            }
        }

        private void btnSave_Click(object sender, EventArgs e)
        {
            StatusDirectory = txtStatusDir.Text.Trim();
            RefreshInterval = (int)numRefreshInterval.Value;
            DefaultTab = cmbDefaultTab.SelectedIndex;
            ShowRecordingOnly = chkShowRecordingOnly.Checked;
            ThumbnailSizeIndex = cmbThumbnailSize.SelectedIndex;
            
            // Persist settings to JSON file
            SaveSettings(StatusDirectory, RefreshInterval, DefaultTab, ShowRecordingOnly, ThumbnailSizeIndex);
            
            this.DialogResult = DialogResult.OK;
            this.Close();
        }

        /// <summary>
        /// Saves settings to gui_settings.json next to the exe, preserving existing keys.
        /// </summary>
        public static void SaveSettings(string statusDir, int refreshInterval, int defaultTab,
                                        bool showRecordingOnly, int thumbnailSizeIndex)
        {
            try
            {
                var json = LoadSettings() ?? new JObject();
                json["status_directory"] = statusDir;
                json["refresh_interval"] = refreshInterval;
                json["default_tab"] = defaultTab;
                json["show_recording_only"] = showRecordingOnly;
                json["thumbnail_size_index"] = thumbnailSizeIndex;
                File.WriteAllText(SettingsFilePath, json.ToString());
            }
            catch (Exception ex)
            {
                Console.WriteLine("[Settings] Error saving settings: " + ex.Message);
            }
        }

        /// <summary>
        /// Saves the window position, size, and maximized state to gui_settings.json.
        /// </summary>
        public static void SaveWindowBounds(Rectangle bounds, FormWindowState state)
        {
            try
            {
                var json = LoadSettings() ?? new JObject();
                json["window_x"] = bounds.X;
                json["window_y"] = bounds.Y;
                json["window_width"] = bounds.Width;
                json["window_height"] = bounds.Height;
                json["window_state"] = (state == FormWindowState.Maximized) ? "Maximized" : "Normal";
                File.WriteAllText(SettingsFilePath, json.ToString());
            }
            catch (Exception ex)
            {
                Console.WriteLine("[Settings] Error saving window bounds: " + ex.Message);
            }
        }

        /// <summary>
        /// Saves the active tab index to gui_settings.json so it is remembered across launches.
        /// </summary>
        public static void SaveDefaultTab(int tabIndex)
        {
            try
            {
                var json = LoadSettings() ?? new JObject();
                json["default_tab"] = tabIndex;
                File.WriteAllText(SettingsFilePath, json.ToString());
            }
            catch (Exception ex)
            {
                Console.WriteLine("[Settings] Error saving default tab: " + ex.Message);
            }
        }

        /// <summary>
        /// Loads settings from gui_settings.json. Returns null if file doesn't exist.
        /// </summary>
        public static JObject LoadSettings()
        {
            try
            {
                if (File.Exists(SettingsFilePath))
                {
                    var text = File.ReadAllText(SettingsFilePath);
                    return JObject.Parse(text);
                }
            }
            catch (Exception ex)
            {
                Console.WriteLine("[Settings] Error loading settings: " + ex.Message);
            }
            return null;
        }
    }
}
