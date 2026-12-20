using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Windows.Forms;
[assembly: AssemblyTitle("freedesktop")]
[assembly: AssemblyVersion("0.1.1.0")]
class Launcher {
    [STAThread]
    static void Main() {
        try {
            string folder = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "freedesktop");
            Directory.CreateDirectory(folder);
            string path = Path.Combine(folder, "freedesktop-0.1.1.html");
            using (Stream page = Assembly.GetExecutingAssembly().GetManifestResourceStream("freedesktop.html"))
            using (FileStream dest = File.Create(path)) page.CopyTo(dest);
            Process.Start(new ProcessStartInfo(path) { UseShellExecute = true });
        } catch (Exception e) {
            MessageBox.Show(e.Message, "freedesktop", MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
    }
}
