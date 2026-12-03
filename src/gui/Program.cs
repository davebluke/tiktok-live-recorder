using System;
using System.IO;
using System.Windows.Forms;

namespace TikTokRecorderGui
{
    static class Program
    {
        private static string CrashLogPath
        {
            get
            {
                try
                {
                    string dir = Path.GetDirectoryName(typeof(Program).Assembly.Location);
                    return Path.Combine(dir, "gui_crash.log");
                }
                catch
                {
                    return Path.Combine(Application.StartupPath, "gui_crash.log");
                }
            }
        }

        /// <summary>
        /// The main entry point for the application.
        /// </summary>
        [STAThread]
        static void Main()
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

            Application.SetUnhandledExceptionMode(UnhandledExceptionMode.CatchException);
            Application.ThreadException += Application_ThreadException;
            AppDomain.CurrentDomain.UnhandledException += CurrentDomain_UnhandledException;

            try
            {
                Application.Run(new MainForm());
            }
            catch (Exception ex)
            {
                LogCrash("Fatal Application.Run Exception", ex);
            }
        }

        private static void Application_ThreadException(object sender, System.Threading.ThreadExceptionEventArgs e)
        {
            LogCrash("Application.ThreadException", e.Exception);
        }

        private static void CurrentDomain_UnhandledException(object sender, UnhandledExceptionEventArgs e)
        {
            LogCrash("AppDomain.UnhandledException (IsTerminating=" + e.IsTerminating + ")", e.ExceptionObject as Exception);
        }

        private static void LogCrash(string context, Exception ex)
        {
            try
            {
                string msg = string.Format(
                    "[{0:yyyy-MM-dd HH:mm:ss}] CRASH in {1}:{2}{3}{2}{2}",
                    DateTime.Now,
                    context,
                    Environment.NewLine,
                    ex != null ? ex.ToString() : "Unknown exception"
                );
                File.AppendAllText(CrashLogPath, msg);
                Console.WriteLine("[GUI CRASH] " + msg);
            }
            catch { }
        }
    }
}
