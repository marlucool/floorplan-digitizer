using System.Diagnostics;
using System.Drawing;
using System.IO.Compression;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using Microsoft.Win32;
using System.Windows.Forms;

namespace Planline.Setup;

internal static class Program
{
    internal const string ProductName = "Planline";
    internal const string InstallMarker = ".planline-installed.json";
    internal const string DataDirectoryName = "Planline";
    internal const string Version = "0.1.2";

    [STAThread]
    private static int Main(string[] args)
    {
        if (!OperatingSystem.IsWindows())
        {
            return 1;
        }

        if (args.Contains("--test-install-recovery", StringComparer.OrdinalIgnoreCase))
            return SetupForm.RunInstallRecoverySelfTests();

        ApplicationConfiguration.Initialize();

        string executable = Environment.ProcessPath ?? Application.ExecutablePath;
        string executableName = Path.GetFileName(executable);
        string executableDirectory = Path.GetDirectoryName(executable)!;

        if (executableName.Equals("Planline.Uninstall.exe", StringComparison.OrdinalIgnoreCase))
        {
            return InstallerMaintenance.Uninstall(executableDirectory);
        }

        if (args.Contains("--cleanup", StringComparer.OrdinalIgnoreCase))
        {
            return 0;
        }

        if (args.Contains("--update-install", StringComparer.OrdinalIgnoreCase))
        {
            string? installPath = ArgumentValue(args, "--install-path");
            if (string.IsNullOrWhiteSpace(installPath))
            {
                MessageBox.Show("The update installer requires an installation path.", "Planline Update",
                    MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 2;
            }
            using var updateForm = new SetupForm(installPath, autoInstall: true);
            Application.Run(updateForm);
            return 0;
        }

        if (File.Exists(Path.Combine(executableDirectory, InstallMarker)))
        {
            return InstalledLauncher.Run(executableDirectory);
        }

        Application.Run(new SetupForm());
        return 0;
    }

    private static string? ArgumentValue(string[] args, string name)
    {
        for (int index = 0; index < args.Length - 1; index++)
        {
            if (args[index].Equals(name, StringComparison.OrdinalIgnoreCase))
                return args[index + 1];
        }
        return null;
    }
}

internal static class InstalledLauncher
{
    // A named, per-session mutex prevents two launcher processes from opening
    // the shared desktop.log or starting competing local API instances.
    private const string InstanceMutexName = @"Local\Planline.Desktop";

    public static int Run(string installDirectory)
    {
        using var instanceMutex = new Mutex(initiallyOwned: false, name: InstanceMutexName);
        bool ownsMutex = false;
        try
        {
            try
            {
                ownsMutex = instanceMutex.WaitOne(0);
            }
            catch (AbandonedMutexException)
            {
                // The previous launcher exited without releasing the mutex.
                // WaitOne has acquired ownership in this case.
                ownsMutex = true;
            }

            if (!ownsMutex)
            {
                MessageBox.Show(
                    "Planline is already starting or running. Switch to the existing Planline window instead of opening another copy.",
                    "Planline",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Information
                );
                return 0;
            }

            return RunSingleInstance(installDirectory);
        }
        finally
        {
            if (ownsMutex)
            {
                instanceMutex.ReleaseMutex();
            }
        }
    }

    private static int RunSingleInstance(string installDirectory)
    {
        string python = Path.Combine(installDirectory, "python", "python.exe");
        string appDirectory = Path.Combine(installDirectory, "app");
        string dataDirectory = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            Program.DataDirectoryName
        );

        if (!File.Exists(python) || !File.Exists(Path.Combine(appDirectory, "planline", "desktop.py")))
        {
            MessageBox.Show(
                "Planline is not installed correctly. Run Planline-Setup.exe again to repair the installation.",
                "Planline",
                MessageBoxButtons.OK,
                MessageBoxIcon.Error
            );
            return 1;
        }

        string logDirectory = Path.Combine(dataDirectory, "logs");
        Directory.CreateDirectory(logDirectory);
        string logPath = Path.Combine(logDirectory, "desktop.log");
        string actualLogPath = logPath;

        var startInfo = new ProcessStartInfo
        {
            FileName = python,
            WorkingDirectory = appDirectory,
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
        };
        startInfo.ArgumentList.Add("-m");
        startInfo.ArgumentList.Add("planline.desktop");
        startInfo.Environment["PLANLINE_DATA_DIR"] = dataDirectory;
        startInfo.Environment["PLANLINE_INSTALL_DIR"] = installDirectory;
        startInfo.Environment["PLANLINE_LAUNCHER_PID"] = Environment.ProcessId.ToString();
        startInfo.Environment["PYTHONPATH"] = appDirectory;
        startInfo.Environment["PYTHONUTF8"] = "1";
        startInfo.Environment["PYTHONUNBUFFERED"] = "1";

        try
        {
            using var process = new Process { StartInfo = startInfo };
            object logLock = new();

            using var log = OpenLogWriter(logPath, out actualLogPath);
            if (!string.Equals(actualLogPath, logPath, StringComparison.OrdinalIgnoreCase))
            {
                log.WriteLine(
                    $"[launcher] The shared desktop.log was locked by another process. " +
                    $"This session is writing to {actualLogPath}."
                );
            }

            process.OutputDataReceived += (_, eventArgs) =>
            {
                if (eventArgs.Data is not null)
                {
                    lock (logLock) log.WriteLine(eventArgs.Data);
                }
            };
            process.ErrorDataReceived += (_, eventArgs) =>
            {
                if (eventArgs.Data is not null)
                {
                    lock (logLock) log.WriteLine("[stderr] " + eventArgs.Data);
                }
            };

            if (!process.Start())
            {
                throw new InvalidOperationException("Windows could not start the private Planline runtime.");
            }

            process.BeginOutputReadLine();
            process.BeginErrorReadLine();
            process.WaitForExit();
            process.WaitForExit();

            if (process.ExitCode != 0)
            {
                MessageBox.Show(
                    $"Planline closed with an error (exit code {process.ExitCode}).\n\n" +
                    $"The startup log is saved at:\n{actualLogPath}",
                    "Planline",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error
                );
            }

            return process.ExitCode;
        }
        catch (Exception exception)
        {
            MessageBox.Show(
                $"Planline could not start.\n\n{exception.Message}\n\nLog: {actualLogPath}",
                "Planline",
                MessageBoxButtons.OK,
                MessageBoxIcon.Error
            );
            return 1;
        }
    }

    private static StreamWriter OpenLogWriter(string logPath, out string actualLogPath)
    {
        actualLogPath = logPath;
        try
        {
            // Permit log viewers/readers while the single-instance mutex
            // protects against competing Planline writers.
            return new StreamWriter(
                new FileStream(logPath, FileMode.Append, FileAccess.Write, FileShare.ReadWrite)
            ) { AutoFlush = true };
        }
        catch (IOException)
        {
            // A stale process or an external tool may still hold the shared
            // log with exclusive access. Do not let that prevent the app opening.
            string directory = Path.GetDirectoryName(logPath)
                ?? throw new IOException("Could not determine the Planline log directory.");
            actualLogPath = Path.Combine(
                directory,
                $"desktop-{DateTime.Now:yyyyMMdd-HHmmss-fff}-{Environment.ProcessId}.log"
            );
            return new StreamWriter(
                new FileStream(actualLogPath, FileMode.CreateNew, FileAccess.Write, FileShare.Read)
            ) { AutoFlush = true };
        }
    }
}

internal static class InstallerMaintenance
{
    public static int Uninstall(string installDirectory)
    {
        var answer = MessageBox.Show(
            "Remove Planline from this computer?\n\nYour OCR crops and datasets will be kept.",
            "Uninstall Planline",
            MessageBoxButtons.YesNo,
            MessageBoxIcon.Question,
            MessageBoxDefaultButton.Button2
        );
        if (answer != DialogResult.Yes)
        {
            return 0;
        }

        if (SetupForm.IsPlanlineRunning(installDirectory))
        {
            MessageBox.Show(
                "Close Planline before uninstalling it.",
                "Uninstall Planline",
                MessageBoxButtons.OK,
                MessageBoxIcon.Warning
            );
            return 1;
        }

        bool removeData = MessageBox.Show(
            "Do you also want to delete your local Planline data, including saved OCR crops and labels?\n\n" +
            "Choose No to keep your datasets.",
            "Remove local data?",
            MessageBoxButtons.YesNo,
            MessageBoxIcon.Warning,
            MessageBoxDefaultButton.Button2
        ) == DialogResult.Yes;

        string desktopShortcut = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory),
            "Planline.lnk"
        );
        string startMenuFolder = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.Programs),
            "Planline"
        );
        string dataDirectory = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            Program.DataDirectoryName
        );

        static string PsLiteral(string value) => "'" + value.Replace("'", "''") + "'";

        // The PowerShell process runs outside the install directory. It waits
        // for this uninstaller process to exit instead of guessing how long
        // Windows will need to release the executable and its loaded files.
        int uninstallerPid = Environment.ProcessId;
        var commands = new List<string>
        {
            `$uninstallerPid = ${uninstallerPid}`,
            "while (Get-Process -Id $uninstallerPid -ErrorAction SilentlyContinue) { Start-Sleep -Milliseconds 200 }",
            "try {",
            `  Remove-Item -LiteralPath ${PsLiteral(desktopShortcut)} -Force -ErrorAction SilentlyContinue`,
            `  Remove-Item -LiteralPath ${PsLiteral(startMenuFolder)} -Recurse -Force -ErrorAction SilentlyContinue`,
            "  Remove-Item -Path 'Registry::HKEY_CURRENT_USER\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\Planline' -Recurse -Force -ErrorAction SilentlyContinue",
            ...(removeData
                ? [`  Remove-Item -LiteralPath ${PsLiteral(dataDirectory)} -Recurse -Force -ErrorAction Stop`]
                : []),
            `  Remove-Item -LiteralPath ${PsLiteral(installDirectory)} -Recurse -Force -ErrorAction Stop`,
            "} catch {",
            "  $logPath = Join-Path $env:TEMP 'Planline-uninstall-error.log'",
            "  $_ | Out-String | Set-Content -LiteralPath $logPath -Encoding UTF8",
            "  exit 1",
            "}",
        };

        var startInfo = new ProcessStartInfo
        {
            FileName = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), "WindowsPowerShell", "v1.0", "powershell.exe"),
            UseShellExecute = false,
            CreateNoWindow = true,
            WindowStyle = ProcessWindowStyle.Hidden,
        };
        startInfo.ArgumentList.Add("-NoProfile");
        startInfo.ArgumentList.Add("-NonInteractive");
        startInfo.ArgumentList.Add("-WindowStyle");
        startInfo.ArgumentList.Add("Hidden");
        startInfo.ArgumentList.Add("-Command");
        startInfo.ArgumentList.Add(string.Join(Environment.NewLine, commands));

        try
        {
            Process.Start(startInfo);
            return 0;
        }
        catch (Exception exception)
        {
            MessageBox.Show(
                $"The uninstaller could not start the cleanup process.\\n\\n{exception.Message}",
                "Uninstall Planline",
                MessageBoxButtons.OK,
                MessageBoxIcon.Error
            );
            return 1;
        }
    }
}

internal sealed class SetupForm : Form
{
    // Keep the bundled interpreter within the Python range supported by PaddlePaddle.
    // 3.13.17 is the latest Python 3.13 Windows installer release.
    private const string PythonVersion = "3.13.17";
    private const string PythonUrl =
        $"https://www.python.org/ftp/python/{PythonVersion}/python-{PythonVersion}-amd64.exe";
    private const string PythonSha256 =
        "5da012101ba2e17113a9a1cd901e9ce1441086f2b7ecb5de06ec94163899a190";
    private const string WebView2BootstrapperUrl =
        "https://go.microsoft.com/fwlink/p/?LinkId=2124703";
    private const string TorchCudaIndex = "https://download.pytorch.org/whl/cu126";
    private const string TorchCpuIndex = "https://download.pytorch.org/whl/cpu";
    private const string TorchVersion = "2.10.0";
    private const string TorchvisionVersion = "0.25.0";
    private const string PaddleVersion = "3.3.0";
    private const string PaddleGpuIndex = "https://www.paddlepaddle.org.cn/packages/stable/cu126/";
    private const string PaddleCpuIndex = "https://www.paddlepaddle.org.cn/packages/stable/cpu/";

    // Paddle and PyTorch ship different Intel OpenMP DLL builds with the same
    // filename (libiomp5md.dll). Importing Paddle first can leave its older DLL
    // loaded, causing PyTorch to fail while loading shm.dll with WinError 127.
    // Initialise PyTorch before importing Paddle or PaddleOCR in every probe.
    private const string DependencyImportProbe =
        "import torch, cv2, fastapi, paddle, paddleocr, webview, ultralytics; ";
    private const string PaddleOcrRuntimeProbe =
        "import torch, paddle, paddleocr; paddle.utils.run_check(); " +
        "print('PADDLE_OCR_READY=' + paddle.__version__)";

    private static readonly HttpClient Http = new(new HttpClientHandler
    {
        AllowAutoRedirect = true,
        AutomaticDecompression = System.Net.DecompressionMethods.All,
    })
    {
        Timeout = TimeSpan.FromMinutes(30),
    };

    private readonly TextBox _installPath = new();
    private readonly RadioButton _gpuOption = new();
    private readonly RadioButton _cpuOption = new();
    private readonly Label _gpuDetection = new();
    private readonly Label _status = new();
    private readonly Label _progressDetail = new();
    private readonly Label _phaseLabel = new();
    private readonly ListView _assetProgress = new();
    private readonly Panel _setupOptions = new();
    private readonly Panel _workPanel = new();
    private readonly ProgressBar _progressBar = new();
    private readonly Dictionary<string, ListViewItem> _assetRows = new(StringComparer.OrdinalIgnoreCase);
    private readonly Button _installButton = new();
    private readonly CheckBox _desktopShortcut = new();
    private readonly CheckBox _launchAfterInstall = new();
    private readonly bool _autoInstall;

    public SetupForm(string? initialInstallDirectory = null, bool autoInstall = false)
    {
        _autoInstall = autoInstall;
        Text = autoInstall ? "Planline Update" : "Planline Setup";
        StartPosition = FormStartPosition.CenterScreen;
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = false;
        MinimizeBox = true;
        ClientSize = new Size(820, 700);
        Font = new Font("Segoe UI", 9.5f);
        BackColor = Color.FromArgb(248, 249, 251);

        BuildInterface();
        DetectNvidia();

        if (!string.IsNullOrWhiteSpace(initialInstallDirectory))
        {
            _installPath.Text = Path.GetFullPath(initialInstallDirectory);
            RestoreInstalledRuntimeChoice(_installPath.Text);
        }

        if (_autoInstall)
        {
            _launchAfterInstall.Checked = true;
            Shown += async (_, _) =>
            {
                await Task.Delay(350);
                await InstallAsync();
            };
        }
    }

    private void RestoreInstalledRuntimeChoice(string installDirectory)
    {
        try
        {
            string marker = Path.Combine(installDirectory, Program.InstallMarker);
            if (!File.Exists(marker)) return;
            using JsonDocument document = JsonDocument.Parse(File.ReadAllText(marker));
            if (!document.RootElement.TryGetProperty("accelerator", out JsonElement value)) return;
            string accelerator = value.GetString() ?? "";
            if (accelerator.StartsWith("cpu", StringComparison.OrdinalIgnoreCase))
                _cpuOption.Checked = true;
            else if (accelerator.StartsWith("cuda", StringComparison.OrdinalIgnoreCase) && _gpuOption.Enabled)
                _gpuOption.Checked = true;
        }
        catch
        {
            // Keep the detected default if an older install marker is unreadable.
        }
    }

    private void BuildInterface()
    {
        var root = new TableLayoutPanel
        {
            Dock = DockStyle.Fill,
            ColumnCount = 1,
            RowCount = 5,
            Padding = new Padding(28, 22, 28, 22),
            BackColor = BackColor,
        };
        root.RowStyles.Add(new RowStyle(SizeType.Absolute, 82));
        root.RowStyles.Add(new RowStyle(SizeType.Absolute, 145));
        root.RowStyles.Add(new RowStyle(SizeType.Absolute, 126));
        root.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
        root.RowStyles.Add(new RowStyle(SizeType.Absolute, 76));
        Controls.Add(root);

        var header = new Panel { Dock = DockStyle.Fill };
        var title = new Label
        {
            Text = "Install Planline",
            Font = new Font("Segoe UI Semibold", 22f, FontStyle.Bold),
            ForeColor = Color.FromArgb(28, 37, 49),
            AutoSize = true,
            Location = new Point(0, 0),
        };
        var subtitle = new Label
        {
            Text = "One installer. No terminal, Python setup or package commands.",
            ForeColor = Color.FromArgb(90, 101, 116),
            AutoSize = true,
            Location = new Point(2, 43),
        };
        header.Controls.Add(title);
        header.Controls.Add(subtitle);
        root.Controls.Add(header, 0, 0);

        var destination = CreateGroup("Installation location");
        _installPath.ReadOnly = false;
        _installPath.Dock = DockStyle.Fill;
        _installPath.Text = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "Programs",
            "Planline"
        );
        var browse = new Button
        {
            Text = "Browse…",
            AutoSize = true,
            Dock = DockStyle.Right,
            Margin = new Padding(8, 0, 0, 0),
        };
        browse.Click += (_, _) => BrowseForFolder();

        var locationRow = new TableLayoutPanel
        {
            Dock = DockStyle.Top,
            Height = 36,
            ColumnCount = 2,
            RowCount = 1,
        };
        locationRow.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
        locationRow.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
        locationRow.Controls.Add(_installPath, 0, 0);
        locationRow.Controls.Add(browse, 1, 0);
        var note = new Label
        {
            Text = "Planline keeps its Python runtime and libraries inside this folder. It will not change your system PATH or other Python installations.",
            ForeColor = Color.FromArgb(90, 101, 116),
            Dock = DockStyle.Top,
            Height = 42,
            Padding = new Padding(0, 9, 0, 0),
        };
        destination.Controls.Add(note);
        destination.Controls.Add(locationRow);
        root.Controls.Add(destination, 0, 1);

        var hardware = CreateGroup("Hardware acceleration");
        _gpuOption.Text = "NVIDIA GPU acceleration (CUDA 12.6)";
        _gpuOption.AutoSize = true;
        _gpuOption.Location = new Point(16, 27);
        _cpuOption.Text = "CPU only (works without an NVIDIA GPU)";
        _cpuOption.AutoSize = true;
        _cpuOption.Location = new Point(16, 57);
        _gpuDetection.Text = "Checking for an NVIDIA GPU…";
        _gpuDetection.ForeColor = Color.FromArgb(90, 101, 116);
        _gpuDetection.AutoSize = true;
        _gpuDetection.Location = new Point(16, 88);
        hardware.Controls.Add(_gpuOption);
        hardware.Controls.Add(_cpuOption);
        hardware.Controls.Add(_gpuDetection);
        root.Controls.Add(hardware, 0, 2);

        var options = _setupOptions;
        options.Dock = DockStyle.Fill;
        _desktopShortcut.Text = "Create a desktop shortcut";
        _desktopShortcut.Checked = true;
        _desktopShortcut.AutoSize = true;
        _desktopShortcut.Location = new Point(0, 5);
        _launchAfterInstall.Text = "Launch Planline when installation finishes";
        _launchAfterInstall.Checked = true;
        _launchAfterInstall.AutoSize = true;
        _launchAfterInstall.Location = new Point(0, 33);
        var info = new Label
        {
            Text = "The installer downloads a private Python runtime, Planline's dependencies, and WebView2 if Windows does not already have it. The NVIDIA option installs the CUDA-enabled PyTorch build; if CUDA cannot start, setup falls back to the CPU build.",
            ForeColor = Color.FromArgb(90, 101, 116),
            AutoSize = false,
            Width = 650,
            Height = 55,
            Location = new Point(0, 67),
        };
        options.Controls.Add(_desktopShortcut);
        options.Controls.Add(_launchAfterInstall);
        options.Controls.Add(info);
        root.Controls.Add(options, 0, 3);

        _workPanel.Dock = DockStyle.Fill;
        _workPanel.Visible = false;
        var workLayout = new TableLayoutPanel
        {
            Dock = DockStyle.Fill,
            ColumnCount = 1,
            RowCount = 3,
            Padding = new Padding(0, 2, 0, 0),
        };
        workLayout.RowStyles.Add(new RowStyle(SizeType.Absolute, 28));
        workLayout.RowStyles.Add(new RowStyle(SizeType.Absolute, 25));
        workLayout.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
        _phaseLabel.Text = "Preparing installation…";
        _phaseLabel.Font = new Font("Segoe UI Semibold", 10.5f, FontStyle.Bold);
        _phaseLabel.ForeColor = Color.FromArgb(28, 37, 49);
        _phaseLabel.Dock = DockStyle.Fill;
        _progressDetail.Text = "Individual downloads and package assets will appear below.";
        _progressDetail.ForeColor = Color.FromArgb(90, 101, 116);
        _progressDetail.Dock = DockStyle.Fill;
        _assetProgress.Dock = DockStyle.Fill;
        _assetProgress.View = View.Details;
        _assetProgress.FullRowSelect = true;
        _assetProgress.GridLines = true;
        _assetProgress.HeaderStyle = ColumnHeaderStyle.Nonclickable;
        _assetProgress.Columns.Add("Component / asset", 360);
        _assetProgress.Columns.Add("Downloaded", 120);
        _assetProgress.Columns.Add("Progress", 100);
        _assetProgress.Columns.Add("Status", 150);
        workLayout.Controls.Add(_phaseLabel, 0, 0);
        workLayout.Controls.Add(_progressDetail, 0, 1);
        workLayout.Controls.Add(_assetProgress, 0, 2);
        _workPanel.Controls.Add(workLayout);
        root.Controls.Add(_workPanel, 0, 3);

        var footer = new TableLayoutPanel
        {
            Dock = DockStyle.Fill,
            ColumnCount = 2,
            RowCount = 2,
        };
        footer.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
        footer.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
        footer.RowStyles.Add(new RowStyle(SizeType.Absolute, 24));
        footer.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
        _status.Text = "Ready to install.";
        _status.ForeColor = Color.FromArgb(65, 75, 90);
        _status.Dock = DockStyle.Fill;
        _progressBar.Dock = DockStyle.Fill;
        _progressBar.Style = ProgressBarStyle.Continuous;
        _progressBar.Visible = false;
        _installButton.Text = "Install Planline";
        _installButton.Width = 150;
        _installButton.Height = 38;
        _installButton.Anchor = AnchorStyles.Right | AnchorStyles.Bottom;
        _installButton.Click += async (_, _) => await InstallAsync();

        footer.Controls.Add(_status, 0, 0);
        footer.Controls.Add(_progressBar, 0, 1);
        footer.Controls.Add(_installButton, 1, 0);
        footer.SetRowSpan(_installButton, 2);
        root.Controls.Add(footer, 0, 4);
    }

    private static GroupBox CreateGroup(string title)
    {
        return new GroupBox
        {
            Text = title,
            Dock = DockStyle.Fill,
            ForeColor = Color.FromArgb(45, 57, 72),
            Padding = new Padding(12, 10, 12, 8),
        };
    }

    private void BrowseForFolder()
    {
        using var dialog = new FolderBrowserDialog
        {
            Description = "Choose where Planline should be installed",
            UseDescriptionForTitle = true,
            SelectedPath = _installPath.Text,
            ShowNewFolderButton = true,
        };
        if (dialog.ShowDialog(this) == DialogResult.OK)
        {
            _installPath.Text = Path.Combine(dialog.SelectedPath, "Planline");
        }
    }

    private void DetectNvidia()
    {
        string? nvidiaSmi = FindNvidiaSmi();
        if (nvidiaSmi is null)
        {
            _gpuOption.Enabled = false;
            _cpuOption.Checked = true;
            _gpuDetection.Text = "No NVIDIA driver utility was found. CPU mode is selected.";
            return;
        }

        string gpuName = QueryNvidiaName(nvidiaSmi);
        _gpuOption.Enabled = true;
        _gpuOption.Checked = true;
        _gpuDetection.Text = string.IsNullOrWhiteSpace(gpuName)
            ? "NVIDIA driver detected. CUDA will be tested during setup."
            : $"Detected: {gpuName}. CUDA will be tested during setup.";
    }

    private static string? FindNvidiaSmi()
    {
        string[] candidates =
        {
            Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), "nvidia-smi.exe"),
            Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "NVIDIA Corporation", "NVSMI", "nvidia-smi.exe"),
            Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86), "NVIDIA Corporation", "NVSMI", "nvidia-smi.exe"),
        };
        return candidates.FirstOrDefault(File.Exists);
    }

    private static string QueryNvidiaName(string executable)
    {
        try
        {
            var info = new ProcessStartInfo
            {
                FileName = executable,
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
            };
            info.ArgumentList.Add("--query-gpu=name");
            info.ArgumentList.Add("--format=csv,noheader");
            using var process = Process.Start(info);
            if (process is null)
            {
                return "";
            }

            Task<string> outputTask = process.StandardOutput.ReadToEndAsync();
            Task<string> errorTask = process.StandardError.ReadToEndAsync();
            if (!process.WaitForExit(5000))
            {
                process.Kill(entireProcessTree: true);
                process.WaitForExit();
                return "";
            }

            string output = outputTask.GetAwaiter().GetResult();
            _ = errorTask.GetAwaiter().GetResult();
            return process.ExitCode == 0 ? output.Trim() : "";
        }
        catch
        {
            return "";
        }
    }

    internal static int RunInstallRecoverySelfTests()
    {
        string root = Path.Combine(Path.GetTempPath(), "PlanlineRecoverySelfTest-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(root);

        static void WriteFolder(string path, string value)
        {
            Directory.CreateDirectory(path);
            File.WriteAllText(Path.Combine(path, "state.txt"), value);
        }

        static string ReadFolder(string path)
        {
            return File.ReadAllText(Path.Combine(path, "state.txt"));
        }

        static void Assert(bool condition, string message)
        {
            if (!condition)
                throw new InvalidOperationException(message);
        }

        try
        {
            Assert(
                DependencyImportProbe.StartsWith("import torch,", StringComparison.Ordinal) &&
                DependencyImportProbe.IndexOf("paddle", StringComparison.Ordinal) > 0,
                "The dependency probe must initialise PyTorch before Paddle/PaddleOCR."
            );
            Assert(
                PaddleOcrRuntimeProbe.StartsWith("import torch, paddle, paddleocr;", StringComparison.Ordinal),
                "The PaddleOCR verification must initialise PyTorch before Paddle."
            );

            // Pending upgrade: both previous folders must be restored.
            string pending = Path.Combine(root, "pending");
            Directory.CreateDirectory(pending);
            WriteFolder(Path.Combine(pending, "app"), "new-app");
            WriteFolder(Path.Combine(pending, "app.previous"), "old-app");
            WriteFolder(Path.Combine(pending, "python"), "new-python");
            WriteFolder(Path.Combine(pending, "python.previous"), "old-python");
            WriteInstallTransaction(
                Path.Combine(pending, ".planline-install-transaction"),
                "pending",
                hadPreviousPython: true,
                hadPreviousApp: true
            );
            RecoverInterruptedInstall(pending);
            Assert(ReadFolder(Path.Combine(pending, "app")) == "old-app", "Pending recovery did not restore the previous app.");
            Assert(ReadFolder(Path.Combine(pending, "python")) == "old-python", "Pending recovery did not restore the previous Python runtime.");
            Assert(!File.Exists(Path.Combine(pending, ".planline-install-transaction")), "Pending recovery left its journal behind.");

            // Committed upgrade: keep the new folders and only clean backups.
            string committed = Path.Combine(root, "committed");
            Directory.CreateDirectory(committed);
            WriteFolder(Path.Combine(committed, "app"), "new-app");
            WriteFolder(Path.Combine(committed, "app.previous"), "old-app");
            WriteFolder(Path.Combine(committed, "python"), "new-python");
            WriteFolder(Path.Combine(committed, "python.previous"), "old-python");
            WriteInstallTransaction(
                Path.Combine(committed, ".planline-install-transaction"),
                "committed",
                hadPreviousPython: true,
                hadPreviousApp: true
            );
            RecoverInterruptedInstall(committed);
            Assert(ReadFolder(Path.Combine(committed, "app")) == "new-app", "Committed recovery replaced the new app.");
            Assert(ReadFolder(Path.Combine(committed, "python")) == "new-python", "Committed recovery replaced the new Python runtime.");
            Assert(!Directory.Exists(Path.Combine(committed, "app.previous")), "Committed recovery retained the old app backup.");
            Assert(!Directory.Exists(Path.Combine(committed, "python.previous")), "Committed recovery retained the old Python backup.");

            // First install interrupted after promotion: remove partial final folders.
            string firstInstall = Path.Combine(root, "first-install");
            Directory.CreateDirectory(firstInstall);
            WriteFolder(Path.Combine(firstInstall, "app"), "partial-app");
            WriteFolder(Path.Combine(firstInstall, "python"), "partial-python");
            WriteInstallTransaction(
                Path.Combine(firstInstall, ".planline-install-transaction"),
                "pending",
                hadPreviousPython: false,
                hadPreviousApp: false
            );
            RecoverInterruptedInstall(firstInstall);
            Assert(!Directory.Exists(Path.Combine(firstInstall, "app")), "First-install rollback retained a partial app.");
            Assert(!Directory.Exists(Path.Combine(firstInstall, "python")), "First-install rollback retained a partial Python runtime.");

            // Pending journal written before either old folder was moved: keep old folders.
            string beforeMove = Path.Combine(root, "before-move");
            Directory.CreateDirectory(beforeMove);
            WriteFolder(Path.Combine(beforeMove, "app"), "old-app");
            WriteFolder(Path.Combine(beforeMove, "python"), "old-python");
            WriteInstallTransaction(
                Path.Combine(beforeMove, ".planline-install-transaction"),
                "pending",
                hadPreviousPython: true,
                hadPreviousApp: true
            );
            RecoverInterruptedInstall(beforeMove);
            Assert(ReadFolder(Path.Combine(beforeMove, "app")) == "old-app", "Pre-move recovery removed the previous app.");
            Assert(ReadFolder(Path.Combine(beforeMove, "python")) == "old-python", "Pre-move recovery removed the previous Python runtime.");

            // Reused Python runtime: app rollback must not delete a runtime that
            // was intentionally left in place and therefore has no python.previous.
            string reusedRuntime = Path.Combine(root, "reused-runtime");
            Directory.CreateDirectory(reusedRuntime);
            WriteFolder(Path.Combine(reusedRuntime, "app"), "new-app");
            WriteFolder(Path.Combine(reusedRuntime, "app.previous"), "old-app");
            WriteFolder(Path.Combine(reusedRuntime, "python"), "reused-python");
            WriteInstallTransaction(
                Path.Combine(reusedRuntime, ".planline-install-transaction"),
                "pending",
                hadPreviousPython: true,
                hadPreviousApp: true
            );
            RecoverInterruptedInstall(reusedRuntime);
            Assert(ReadFolder(Path.Combine(reusedRuntime, "app")) == "old-app", "Reused-runtime recovery did not restore the previous app.");
            Assert(ReadFolder(Path.Combine(reusedRuntime, "python")) == "reused-python", "Reused-runtime recovery deleted the untouched Python runtime.");

            // Legacy interrupted installs without a journal still restore .previous folders.
            string legacy = Path.Combine(root, "legacy");
            Directory.CreateDirectory(legacy);
            WriteFolder(Path.Combine(legacy, "app"), "partial-app");
            WriteFolder(Path.Combine(legacy, "app.previous"), "old-app");
            WriteFolder(Path.Combine(legacy, "python"), "partial-python");
            WriteFolder(Path.Combine(legacy, "python.previous"), "old-python");
            RecoverInterruptedInstall(legacy);
            Assert(ReadFolder(Path.Combine(legacy, "app")) == "old-app", "Legacy recovery did not restore the app backup.");
            Assert(ReadFolder(Path.Combine(legacy, "python")) == "old-python", "Legacy recovery did not restore the Python backup.");

            return 0;
        }
        catch
        {
            return 1;
        }
        finally
        {
            DeleteDirectoryIfExists(root);
        }
    }

    private static void DeleteDirectoryIfExists(string path)
    {
        if (Directory.Exists(path))
            Directory.Delete(path, recursive: true);
    }

    private static void RestoreDirectoryBackup(string currentPath, string backupPath, bool hadPrevious)
    {
        if (Directory.Exists(backupPath))
        {
            DeleteDirectoryIfExists(currentPath);
            Directory.Move(backupPath, currentPath);
        }
        else if (!hadPrevious)
        {
            // On a first install there is no prior directory to restore. Remove
            // a partially promoted directory when rolling back an interrupted swap.
            DeleteDirectoryIfExists(currentPath);
        }
    }

    private static void WriteInstallTransaction(
        string markerPath,
        string state,
        bool hadPreviousPython,
        bool hadPreviousApp)
    {
        string temporaryPath = markerPath + ".tmp";
        File.WriteAllText(
            temporaryPath,
            JsonSerializer.Serialize(new
            {
                state,
                had_previous_python = hadPreviousPython,
                had_previous_app = hadPreviousApp
            })
        );
        File.Move(temporaryPath, markerPath, overwrite: true);
    }

    private static void RecoverInterruptedInstall(string installDirectory)
    {
        string appDirectory = Path.Combine(installDirectory, "app");
        string appStagingDirectory = Path.Combine(installDirectory, "app.staging");
        string appBackupDirectory = Path.Combine(installDirectory, "app.previous");
        string pythonDirectory = Path.Combine(installDirectory, "python");
        string pythonStagingDirectory = Path.Combine(installDirectory, "python.staging");
        string pythonBackupDirectory = Path.Combine(installDirectory, "python.previous");
        string markerPath = Path.Combine(installDirectory, ".planline-install-transaction");

        bool hasMarker = File.Exists(markerPath);
        bool committed = false;
        bool hadPreviousPython = false;
        bool hadPreviousApp = false;

        if (hasMarker)
        {
            try
            {
                using JsonDocument marker = JsonDocument.Parse(File.ReadAllText(markerPath));
                JsonElement root = marker.RootElement;
                committed = root.TryGetProperty("state", out JsonElement state) &&
                    string.Equals(state.GetString(), "committed", StringComparison.OrdinalIgnoreCase);
                hadPreviousPython = root.TryGetProperty("had_previous_python", out JsonElement previousPython) &&
                    previousPython.ValueKind == JsonValueKind.True;
                hadPreviousApp = root.TryGetProperty("had_previous_app", out JsonElement previousApp) &&
                    previousApp.ValueKind == JsonValueKind.True;
            }
            catch
            {
                // A malformed transaction record is treated as uncommitted.
                // Existing backups are still preferred over potentially partial files.
            }
        }

        if (committed)
        {
            DeleteDirectoryIfExists(appBackupDirectory);
            DeleteDirectoryIfExists(pythonBackupDirectory);
        }
        else if (hasMarker)
        {
            RestoreDirectoryBackup(appDirectory, appBackupDirectory, hadPreviousApp);
            RestoreDirectoryBackup(pythonDirectory, pythonBackupDirectory, hadPreviousPython);
        }
        else
        {
            // Recover backups left by installers predating the transaction journal.
            if (Directory.Exists(appBackupDirectory))
            {
                DeleteDirectoryIfExists(appDirectory);
                Directory.Move(appBackupDirectory, appDirectory);
            }
            if (Directory.Exists(pythonBackupDirectory))
            {
                DeleteDirectoryIfExists(pythonDirectory);
                Directory.Move(pythonBackupDirectory, pythonDirectory);
            }
        }

        DeleteDirectoryIfExists(appStagingDirectory);
        DeleteDirectoryIfExists(pythonStagingDirectory);
        if (hasMarker)
            File.Delete(markerPath);
        File.Delete(markerPath + ".tmp");
    }

    private async Task InstallAsync()
    {
        _installButton.Enabled = false;
        _installButton.Text = "Installing…";
        _gpuOption.Enabled = false;
        _cpuOption.Enabled = false;
        _installPath.Enabled = false;
        _progressBar.Visible = true;
        _progressBar.Style = ProgressBarStyle.Marquee;
        _progressBar.MarqueeAnimationSpeed = 24;
        _setupOptions.Visible = false;
        _workPanel.Visible = true;
        _assetProgress.Items.Clear();
        _assetRows.Clear();
        _progressDetail.Text = "Starting setup. Large machine-learning packages can take several minutes.";

        string installDirectory = "";
        bool useGpu = _gpuOption.Checked;
        bool cpuFallback = false;
        string ocrAccelerator = "not-installed";
        string tempDirectory = Path.Combine(
            Path.GetTempPath(),
            $"PlanlineSetup-{Environment.ProcessId}-{Guid.NewGuid():N}"
        );

        try
        {
            if (!Environment.Is64BitOperatingSystem)
            {
                throw new InvalidOperationException("Planline's Windows installer requires 64-bit Windows.");
            }

            installDirectory = Path.GetFullPath(_installPath.Text.Trim());
            if (string.IsNullOrWhiteSpace(installDirectory) ||
                Path.GetPathRoot(installDirectory)?.Equals(installDirectory, StringComparison.OrdinalIgnoreCase) == true)
            {
                throw new InvalidOperationException("Choose a folder below a drive, not the drive root.");
            }

            if (IsPlanlineRunning(installDirectory))
            {
                throw new InvalidOperationException("Close Planline before installing or updating it.");
            }

            string marker = Path.Combine(installDirectory, Program.InstallMarker);
            bool existingInstall = File.Exists(marker);
            if (Directory.Exists(installDirectory) && !existingInstall &&
                Directory.EnumerateFileSystemEntries(installDirectory).Any())
            {
                throw new InvalidOperationException(
                    "The selected folder is not empty and is not a Planline installation. Choose an empty folder."
                );
            }

            string? driveRoot = Path.GetPathRoot(installDirectory);
            long minimumFreeSpace = existingInstall ? 3L * 1024 * 1024 * 1024 : 12L * 1024 * 1024 * 1024;
            if (driveRoot is null || new DriveInfo(driveRoot).AvailableFreeSpace < minimumFreeSpace)
            {
                throw new InvalidOperationException(
                    existingInstall
                        ? "At least 3 GB of free space is required to update Planline safely."
                        : "At least 12 GB of free space is recommended for the application and its machine-learning runtime."
                );
            }

            Directory.CreateDirectory(installDirectory);
            RecoverInterruptedInstall(installDirectory);
            string cacheDirectory = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                Program.DataDirectoryName,
                "installer-cache"
            );
            Directory.CreateDirectory(cacheDirectory);
            Directory.CreateDirectory(tempDirectory);
            // Keep the verified Python bootstrapper across installer runs and reinstalls.
            string pythonInstaller = Path.Combine(cacheDirectory, $"python-{PythonVersion}-amd64.exe");
            string webViewInstaller = Path.Combine(tempDirectory, "MicrosoftEdgeWebView2Setup.exe");

            string pythonDirectory = Path.Combine(installDirectory, "python");
            string pythonStagingDirectory = Path.Combine(installDirectory, "python.staging");
            string python = Path.Combine(pythonDirectory, "python.exe");
            bool reusePythonRuntime = existingInstall && File.Exists(python) &&
                await IsCompatiblePythonRuntimeAsync(python);
            if (!reusePythonRuntime)
            {
                // Build a replacement runtime beside the working one. Do not
                // remove the installed Python until the new app and dependencies
                // have passed their health checks.
                DeleteDirectoryIfExists(pythonStagingDirectory);
                Directory.CreateDirectory(pythonStagingDirectory);
                python = Path.Combine(pythonStagingDirectory, "python.exe");

                await SetStatusAsync("Downloading the private Python runtime…");
                await DownloadFileAsync(PythonUrl, pythonInstaller);
                try
                {
                    await VerifySha256Async(pythonInstaller, PythonSha256);
                }
                catch (InvalidOperationException)
                {
                    // A stale/corrupt cached bootstrapper must not poison every
                    // future setup attempt. VerifySha256Async deletes bad files.
                    await SetStatusAsync("Cached Python installer failed verification. Downloading a fresh copy…");
                    await DownloadFileAsync(PythonUrl, pythonInstaller);
                    await VerifySha256Async(pythonInstaller, PythonSha256);
                }

                await SetStatusAsync("Installing Planline's private Python runtime…");
                await RunProcessAsync(
                    pythonInstaller,
                    new[]
                    {
                        "/quiet",
                        "InstallAllUsers=0",
                        "PrependPath=0",
                        "Include_pip=1",
                        "Include_launcher=0",
                        "InstallLauncherAllUsers=0",
                        "Include_test=0",
                        "Include_doc=0",
                        "Shortcuts=0",
                        $"TargetDir={pythonStagingDirectory}",
                    },
                    installDirectory
                );
            }
            else
            {
                await SetStatusAsync("Keeping your existing private Python and ML runtime…");
            }

            if (!File.Exists(python))
                throw new InvalidOperationException("The private Python runtime is missing after setup.");

            if (!IsWebView2Installed())
            {
                await SetStatusAsync("Downloading Microsoft WebView2…");
                await DownloadFileAsync(WebView2BootstrapperUrl, webViewInstaller);
                await SetStatusAsync("Verifying Microsoft WebView2 signature…");
                await VerifyMicrosoftAuthenticodeSignatureAsync(webViewInstaller, installDirectory);
                await SetStatusAsync("Installing Microsoft WebView2…");
                await RunProcessAsync(webViewInstaller, new[] { "/silent", "/install" }, installDirectory);
                if (!IsWebView2Installed())
                {
                    throw new InvalidOperationException(
                        "WebView2 could not be installed. Windows needs the Microsoft WebView2 Runtime to open Planline's desktop window."
                    );
                }
            }

            string appDirectory = Path.Combine(installDirectory, "app");
            string stagingAppDirectory = Path.Combine(installDirectory, "app.staging");
            string backupAppDirectory = Path.Combine(installDirectory, "app.previous");

            DeleteDirectoryIfExists(stagingAppDirectory);
            Directory.CreateDirectory(stagingAppDirectory);
            appDirectory = stagingAppDirectory;

            await SetStatusAsync("Unpacking Planline…");
            using (Stream? source = Assembly.GetExecutingAssembly().GetManifestResourceStream("Planline.Source.zip"))
            {
                if (source is null)
                {
                    throw new InvalidOperationException("The installer does not contain the Planline application files.");
                }
                using var archive = new ZipArchive(source, ZipArchiveMode.Read);
                archive.ExtractToDirectory(appDirectory, overwriteFiles: true);
            }

            if (!File.Exists(Path.Combine(appDirectory, "yolo_floorplan.pt")) ||
                !File.Exists(Path.Combine(appDirectory, "planline", "desktop.py")))
            {
                throw new InvalidOperationException("The application archive is incomplete (model or desktop launcher missing).");
            }

            string dependencyFingerprint = GetDependencyFingerprint(appDirectory, useGpu);
            bool previousCpuFallback = useGpu && IsCpuFallback(marker);
            bool reuseDependencies = reusePythonRuntime &&
                ReadDependencyFingerprint(marker) == dependencyFingerprint &&
                await HasHealthyDependenciesAsync(python, appDirectory, useGpu && !previousCpuFallback);

            if (reuseDependencies)
            {
                await SetStatusAsync("Keeping your existing Python, PyTorch and PaddleOCR packages…");
                using JsonDocument previousMarker = JsonDocument.Parse(File.ReadAllText(marker));
                if (previousMarker.RootElement.TryGetProperty("accelerator", out JsonElement previousAccelerator))
                    cpuFallback = useGpu && string.Equals(previousAccelerator.GetString(), "cpu-fallback", StringComparison.OrdinalIgnoreCase);
                if (previousMarker.RootElement.TryGetProperty("ocr_accelerator", out JsonElement previousOcr))
                    ocrAccelerator = previousOcr.GetString() ?? "cpu";
            }
            else
            {
                if (reusePythonRuntime)
                {
                    // The dependency fingerprint changed (or the existing environment
                    // failed its health probe). Never mutate the working runtime in place:
                    // stage a clean interpreter and promote it only after all probes pass.
                    await SetStatusAsync("Preparing a replacement Python runtime while keeping the current installation intact…");
                    DeleteDirectoryIfExists(pythonStagingDirectory);
                    Directory.CreateDirectory(pythonStagingDirectory);

                    await DownloadFileAsync(PythonUrl, pythonInstaller);
                    try
                    {
                        await VerifySha256Async(pythonInstaller, PythonSha256);
                    }
                    catch (InvalidOperationException)
                    {
                        await SetStatusAsync("Cached Python installer failed verification. Downloading a fresh copy…");
                        await DownloadFileAsync(PythonUrl, pythonInstaller);
                        await VerifySha256Async(pythonInstaller, PythonSha256);
                    }

                    await RunProcessAsync(
                        pythonInstaller,
                        new[]
                        {
                            "/quiet",
                            "InstallAllUsers=0",
                            "PrependPath=0",
                            "Include_pip=1",
                            "Include_launcher=0",
                            "InstallLauncherAllUsers=0",
                            "Include_test=0",
                            "Include_doc=0",
                            "Shortcuts=0",
                            $"TargetDir={pythonStagingDirectory}",
                        },
                        installDirectory
                    );
                    python = Path.Combine(pythonStagingDirectory, "python.exe");
                    reusePythonRuntime = false;
                }

                await SetStatusAsync(useGpu
                    ? "Installing NVIDIA-enabled PyTorch (CUDA 12.6)…"
                    : "Installing the CPU PyTorch runtime…");

                if (!reusePythonRuntime || !HasTorchForRequestedMode(marker, useGpu))
                {
                    if (useGpu)
                    {
                        try
                        {
                            await InstallTorchAsync(python, TorchCudaIndex);
                            string cudaStatus = await RunProcessAsync(
                                python,
                                new[] { "-c", "import torch; print('CUDA_AVAILABLE=' + str(torch.cuda.is_available()))" },
                                appDirectory
                            );
                            if (!cudaStatus.Contains("CUDA_AVAILABLE=True", StringComparison.Ordinal))
                                throw new InvalidOperationException("The installed CUDA runtime did not detect a usable NVIDIA GPU.");
                        }
                        catch (Exception)
                        {
                            cpuFallback = true;
                            await SetStatusAsync("CUDA was unavailable. Installing the CPU-compatible runtime instead…");
                            await RunProcessAsync(
                                python,
                                new[] { "-m", "pip", "uninstall", "-y", "torch", "torchvision" },
                                appDirectory
                            );
                            await InstallTorchAsync(python, TorchCpuIndex);
                        }
                    }
                    else
                    {
                        await InstallTorchAsync(python, TorchCpuIndex);
                    }
                }
                else
                {
                    await SetStatusAsync("Keeping the compatible existing PyTorch runtime…");
                }

                await SetStatusAsync("Installing Planline's application libraries…");
                await RunProcessAsync(
                    python,
                    new[]
                    {
                        "-m", "pip", "install",
                        "--disable-pip-version-check",
                        "--no-warn-script-location",
                        "-r", Path.Combine(appDirectory, "requirements-desktop.txt"),
                    },
                    appDirectory
                );

                // Provision OCR in the same private Python environment as Planline.
                ocrAccelerator = await InstallPaddleOcrAsync(
                    python,
                    appDirectory,
                    requestGpu: useGpu && !cpuFallback
                );
            }

            await SetStatusAsync("Checking the installed application…");
            await RunProcessAsync(
                python,
                new[]
                {
                    "-c",
                    DependencyImportProbe +
                    "print('Planline dependencies ready; torch=' + torch.__version__ + '; paddle=' + paddle.__version__)",
                },
                appDirectory
            );
            await VerifyTorchRuntimeAsync(
                python,
                expectCuda: useGpu && !cpuFallback
            );

            // Swap the staged runtime and app as one recoverable transaction.
            // The journal lets the next installer run roll back both folders if
            // Windows is interrupted between their directory renames.
            string finalAppDirectory = Path.Combine(installDirectory, "app");
            string backupDirectory = Path.Combine(installDirectory, "app.previous");
            string pythonBackupDirectory = Path.Combine(installDirectory, "python.previous");
            string transactionMarker = Path.Combine(installDirectory, ".planline-install-transaction");
            bool replacePythonRuntime = !reusePythonRuntime;
            // Record whether a Python runtime existed before the transaction,
            // even when it is deliberately reused and therefore has no backup folder.
            // Recovery must preserve an untouched runtime when only the app is swapped.
            bool hadPreviousPython = Directory.Exists(pythonDirectory);
            bool hadPreviousApp = Directory.Exists(finalAppDirectory);

            WriteInstallTransaction(transactionMarker, "pending", hadPreviousPython, hadPreviousApp);
            try
            {
                if (replacePythonRuntime)
                {
                    if (hadPreviousPython)
                        Directory.Move(pythonDirectory, pythonBackupDirectory);
                    Directory.Move(pythonStagingDirectory, pythonDirectory);
                    python = Path.Combine(pythonDirectory, "python.exe");
                }

                if (hadPreviousApp)
                    Directory.Move(finalAppDirectory, backupDirectory);

                Directory.Move(appDirectory, finalAppDirectory);
                appDirectory = finalAppDirectory;

                WriteInstallTransaction(transactionMarker, "committed", hadPreviousPython, hadPreviousApp);
            }
            catch
            {
                RecoverInterruptedInstall(installDirectory);
                throw;
            }

            // A committed journal makes interrupted cleanup safe: the next run
            // keeps the new folders and removes any leftover backups.
            DeleteDirectoryIfExists(backupDirectory);
            DeleteDirectoryIfExists(pythonBackupDirectory);
            File.Delete(transactionMarker);
            File.Delete(transactionMarker + ".tmp");

            await SetStatusAsync("Creating shortcuts and registering Planline…");
            string setupExecutable = Environment.ProcessPath ?? Application.ExecutablePath;
            string appExecutable = Path.Combine(installDirectory, "Planline.exe");
            string uninstallerExecutable = Path.Combine(installDirectory, "Planline.Uninstall.exe");
            CopyExecutable(setupExecutable, appExecutable);
            CopyExecutable(setupExecutable, uninstallerExecutable);

            string dataDirectory = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                Program.DataDirectoryName
            );
            Directory.CreateDirectory(dataDirectory);
            var markerData = new
            {
                product = Program.ProductName,
                version = Program.Version,
                installed_at_utc = DateTimeOffset.UtcNow,
                data_directory = dataDirectory,
                python_version = PythonVersion,
                accelerator = cpuFallback ? "cpu-fallback" : (useGpu ? "cuda-12.6" : "cpu"),
                ocr_accelerator = ocrAccelerator,
                dependency_fingerprint = GetDependencyFingerprint(appDirectory, useGpu),
            };
            File.WriteAllText(marker, JsonSerializer.Serialize(markerData, new JsonSerializerOptions { WriteIndented = true }));

            try
            {
                CreateStartMenuShortcuts(installDirectory, appExecutable, uninstallerExecutable);
                if (_desktopShortcut.Checked)
                {
                    CreateShortcut(
                        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), "Planline.lnk"),
                        appExecutable,
                        installDirectory,
                        "Planline floor-plan and OCR workspace"
                    );
                }
                RegisterUninstallEntry(installDirectory, uninstallerExecutable);
            }
            catch (Exception exception)
            {
                await SetStatusAsync("Installed; Windows shortcut registration needs attention.");
                MessageBox.Show(
                    $"Planline was installed, but Windows could not create every shortcut or uninstall entry.\n\n{exception.Message}",
                    "Planline Setup",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Warning
                );
            }

            _progressBar.Style = ProgressBarStyle.Continuous;
            _progressBar.Value = 100;
            _status.Text = "Installation complete.";

            string result = cpuFallback
                ? $"Planline is installed. PyTorch CUDA could not be started, so detector inference uses CPU. PaddleOCR runtime: {ocrAccelerator}."
                : useGpu
                    ? $"Planline is installed with NVIDIA PyTorch acceleration. PaddleOCR runtime: {ocrAccelerator}."
                    : $"Planline is installed with the CPU PyTorch runtime. PaddleOCR runtime: {ocrAccelerator}.";

            if (_autoInstall)
            {
                _status.Text = "Update complete. Restarting Planline…";
            }
            else
            {
                MessageBox.Show(
                    result + "\n\nOpen Planline from the desktop or Start menu.",
                    "Planline Setup",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Information
                );
            }

            if (_launchAfterInstall.Checked)
            {
                Process.Start(new ProcessStartInfo(appExecutable) { UseShellExecute = true });
            }

            Close();
        }
        catch (Exception exception)
        {
            _status.Text = "Installation did not finish.";
            _progressBar.Style = ProgressBarStyle.Continuous;
            _progressBar.Value = 0;
            MessageBox.Show(
                $"Planline could not be installed.\n\n{exception.Message}\n\n" +
                "You can run this installer again after resolving the issue.",
                "Planline Setup",
                MessageBoxButtons.OK,
                MessageBoxIcon.Error
            );
            _installButton.Enabled = true;
            _installButton.Text = "Retry";
            _gpuOption.Enabled = true;
            _cpuOption.Enabled = true;
            _installPath.Enabled = true;
            _workPanel.Visible = false;
            _setupOptions.Visible = true;
        }
        finally
        {
            try
            {
                DeleteDirectoryIfExists(tempDirectory);
            }
            catch (Exception cleanupException)
            {
                MessageBox.Show(
                    $"Planline installed or setup stopped, but temporary installer files could not be removed. " +
                    $"Delete this folder manually after closing setup:\\n{tempDirectory}\\n\\n{cleanupException.Message}",
                    "Planline Setup",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Warning
                );
            }
        }
    }

    private static string GetDependencyFingerprint(string appDirectory, bool useGpu)
    {
        string desktopRequirements = File.ReadAllText(Path.Combine(appDirectory, "requirements-desktop.txt"));
        string ocrRequirements = File.ReadAllText(Path.Combine(appDirectory, "requirements-ocr-paddle.txt"));
        string input = string.Join("\n--PLANLINE-DEPENDENCY-BOUNDARY--\n",
            PythonVersion,
            useGpu ? "cuda-12.6" : "cpu",
            desktopRequirements,
            ocrRequirements);
        return Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(input))).ToLowerInvariant();
    }

    private static string? ReadDependencyFingerprint(string marker)
    {
        try
        {
            using JsonDocument document = JsonDocument.Parse(File.ReadAllText(marker));
            return document.RootElement.TryGetProperty("dependency_fingerprint", out JsonElement value)
                ? value.GetString()
                : null;
        }
        catch { return null; }
    }

    private static bool IsCpuFallback(string marker)
    {
        try
        {
            using JsonDocument document = JsonDocument.Parse(File.ReadAllText(marker));
            return document.RootElement.TryGetProperty("accelerator", out JsonElement value) &&
                string.Equals(value.GetString(), "cpu-fallback", StringComparison.OrdinalIgnoreCase);
        }
        catch
        {
            return false;
        }
    }

    private static bool HasTorchForRequestedMode(string marker, bool useGpu)
    {
        try
        {
            using JsonDocument document = JsonDocument.Parse(File.ReadAllText(marker));
            if (!document.RootElement.TryGetProperty("accelerator", out JsonElement value))
                return false;
            string accelerator = value.GetString() ?? "";
            // A GPU request can reuse a CPU fallback only when the caller's
            // requested mode is CPU; GPU requests must validate CUDA separately.
            return useGpu
                ? accelerator.StartsWith("cuda", StringComparison.OrdinalIgnoreCase)
                : accelerator.StartsWith("cpu", StringComparison.OrdinalIgnoreCase);
        }
        catch
        {
            return false;
        }
    }

    private async Task<bool> HasHealthyDependenciesAsync(string python, string appDirectory, bool requireCuda)
    {
        try
        {
            string probe = DependencyImportProbe + (requireCuda
                ? "assert torch.cuda.is_available(), 'CUDA runtime unavailable'; print('PLANLINE_DEPENDENCIES_READY')"
                : "print('PLANLINE_DEPENDENCIES_READY')");
            string result = await RunProcessAsync(python, new[] { "-c", probe }, appDirectory);
            if (!result.Contains("PLANLINE_DEPENDENCIES_READY", StringComparison.Ordinal)) return false;
            await RunProcessAsync(python, new[] { "-m", "pip", "check" }, appDirectory);
            return true;
        }
        catch { return false; }
    }

    private async Task<bool> IsCompatiblePythonRuntimeAsync(string python)
    {
        try
        {
            string output = await RunProcessAsync(
                python,
                new[]
                {
                    "-c",
                    "import sys; print('.'.join(str(part) for part in sys.version_info[:3]))",
                },
                Path.GetDirectoryName(python)!
            );

            return output
                .Split(new[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries)
                .Any(line => line.Trim() == PythonVersion);
        }
        catch
        {
            // A missing, damaged or obsolete private runtime must be replaced
            // rather than silently reused during an application update.
            return false;
        }
    }

    private async Task<string> InstallPaddleOcrAsync(
        string python,
        string appDirectory,
        bool requestGpu
    )
    {
        bool usePaddleGpu = false;

        if (requestGpu)
        {
            try
            {
                await SetStatusAsync("Checking PaddlePaddle GPU compatibility…");
                string capabilityOutput = await RunProcessAsync(
                    python,
                    new[]
                    {
                        "-c",
                        "import torch; c=torch.cuda.get_device_capability(0); print('PADDLE_CC=' + str(c[0] * 10 + c[1]))",
                    },
                    appDirectory
                );
                string? capabilityLine = capabilityOutput
                    .Split(new[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries)
                    .FirstOrDefault(line => line.Trim().StartsWith("PADDLE_CC=", StringComparison.Ordinal));
                int capability = 0;
                if (capabilityLine is not null)
                    int.TryParse(capabilityLine.Trim()["PADDLE_CC=".Length..], out capability);

                // Paddle's published Windows GPU packages document support above
                // SM 7.5. Do not install a GPU wheel on an unsupported device.
                if (capability > 75 && capability < 120)
                {
                    await SetStatusAsync("Installing PaddlePaddle GPU runtime (CUDA 12.6)…");
                    try
                    {
                        await RunProcessAsync(
                            python,
                            new[]
                            {
                                "-m", "pip", "install",
                                "--disable-pip-version-check",
                                "--extra-index-url", PaddleGpuIndex,
                                $"paddlepaddle-gpu=={PaddleVersion}",
                            },
                            appDirectory
                        );
                        string gpuCheck = await RunProcessAsync(
                            python,
                            new[]
                            {
                                "-c",
                                "import paddle; print('PADDLE_CUDA=' + str(paddle.device.is_compiled_with_cuda())); " +
                                "print('PADDLE_GPU_COUNT=' + str(paddle.device.cuda.device_count()))",
                            },
                            appDirectory
                        );
                        usePaddleGpu =
                            gpuCheck.Contains("PADDLE_CUDA=True", StringComparison.Ordinal) &&
                            !gpuCheck.Contains("PADDLE_GPU_COUNT=0", StringComparison.Ordinal);
                        if (!usePaddleGpu)
                            throw new InvalidOperationException("PaddlePaddle's CUDA runtime did not detect a usable GPU.");
                    }
                    catch (Exception)
                    {
                        // Remove an incomplete or unusable GPU wheel before installing CPU PaddlePaddle.
                        try
                        {
                            await RunProcessAsync(
                                python,
                                new[] { "-m", "pip", "uninstall", "-y", "paddlepaddle-gpu", "paddlepaddle" },
                                appDirectory
                            );
                        }
                        catch (Exception)
                        {
                            // A package that failed before installation may not need removal.
                        }
                        usePaddleGpu = false;
                    }
                }
            }
            catch (Exception)
            {
                // Missing CUDA, an unsupported GPU, or a failed capability probe uses CPU PaddlePaddle.
                usePaddleGpu = false;
            }
        }

        if (!usePaddleGpu)
        {
            await SetStatusAsync("Installing PaddlePaddle CPU runtime…");
            await RunProcessAsync(
                python,
                new[]
                {
                    "-m", "pip", "install",
                    "--disable-pip-version-check",
                    "--extra-index-url", PaddleCpuIndex,
                    $"paddlepaddle=={PaddleVersion}",
                },
                appDirectory
            );
        }

        await SetStatusAsync("Installing PaddleOCR recognition tools…");
        await RunProcessAsync(
            python,
            new[]
            {
                "-m", "pip", "install",
                "--disable-pip-version-check",
                "--no-warn-script-location",
                "-r", Path.Combine(appDirectory, "requirements-ocr-paddle.txt"),
            },
            appDirectory
        );

        await SetStatusAsync("Checking Python package consistency…");
        await RunProcessAsync(
            python,
            new[] { "-m", "pip", "check" },
            appDirectory
        );

        await SetStatusAsync("Verifying the PaddleOCR runtime…");
        string verification = await RunProcessAsync(
            python,
            new[]
            {
                "-c",
                PaddleOcrRuntimeProbe,
            },
            appDirectory
        );
        if (!verification.Contains("PADDLE_OCR_READY=", StringComparison.Ordinal))
            throw new InvalidOperationException("PaddleOCR did not pass its runtime verification.");

        return usePaddleGpu ? "cuda-12.6" : "cpu";
    }

    private async Task InstallTorchAsync(string python, string indexUrl)
    {
        await RunProcessAsync(
            python,
            new[]
            {
                "-m", "pip", "install",
                "--progress-bar", "on",
                "--disable-pip-version-check",
                "--index-url", indexUrl,
                $"torch=={TorchVersion}",
                $"torchvision=={TorchvisionVersion}",
            },
            Path.GetDirectoryName(python)!
        );
    }

    private async Task VerifyTorchRuntimeAsync(string python, bool expectCuda)
    {
        const string probe =
            "import torch, torchvision; " +
            "print('PLANLINE_TORCH=' + torch.__version__); " +
            "print('PLANLINE_TORCHVISION=' + torchvision.__version__); " +
            "print('PLANLINE_CUDA=' + str(torch.version.cuda or 'cpu')); " +
            "print('PLANLINE_CUDA_AVAILABLE=' + str(torch.cuda.is_available()))";
        string output = await RunProcessAsync(
            python,
            new[] { "-c", probe },
            Path.GetDirectoryName(python)!
        );

        if (!output.Contains("PLANLINE_TORCH=" + TorchVersion, StringComparison.Ordinal) ||
            !output.Contains("PLANLINE_TORCHVISION=" + TorchvisionVersion, StringComparison.Ordinal))
        {
            throw new InvalidOperationException(
                "The application dependency installation replaced the PyTorch runtime selected by Planline Setup. " +
                $"Expected torch {TorchVersion} and torchvision {TorchvisionVersion}. Output: {output}"
            );
        }

        bool cudaAvailable = output.Contains("PLANLINE_CUDA_AVAILABLE=True", StringComparison.Ordinal);
        bool cuda126 = output.Contains("PLANLINE_CUDA=12.6", StringComparison.Ordinal);
        if (expectCuda && (!cudaAvailable || !cuda126))
        {
            throw new InvalidOperationException(
                "The final installed PyTorch runtime is not the verified CUDA 12.6 build. " +
                "The installer will not report GPU acceleration for this environment."
            );
        }
        if (!expectCuda && (cudaAvailable || !output.Contains("PLANLINE_CUDA=cpu", StringComparison.Ordinal)))
        {
            throw new InvalidOperationException(
                "The final installed PyTorch runtime does not match the selected CPU installation mode."
            );
        }
    }

    private Task SetStatusAsync(string message)
    {
        void Update()
        {
            _status.Text = message;
            _phaseLabel.Text = message;
            _status.Refresh();
        }
        if (InvokeRequired) BeginInvoke((Action)Update);
        else Update();
        return Task.CompletedTask;
    }

    private void SetProgressDetail(string message)
    {
        if (!IsHandleCreated || IsDisposed) return;
        if (InvokeRequired) BeginInvoke((Action)(() => _progressDetail.Text = message));
        else _progressDetail.Text = message;
    }

    private void UpdateAsset(string name, long downloaded, long? total, string status)
    {
        void Update()
        {
            if (!_assetRows.TryGetValue(name, out ListViewItem? item))
            {
                item = new ListViewItem(name);
                item.SubItems.Add("—");
                item.SubItems.Add("—");
                item.SubItems.Add(status);
                _assetProgress.Items.Add(item);
                _assetRows[name] = item;
            }
            item.SubItems[1].Text = total is > 0
                ? $"{FormatBytes(downloaded)} / {FormatBytes(total.Value)}"
                : FormatBytes(downloaded);
            item.SubItems[2].Text = total is > 0
                ? $"{Math.Clamp(downloaded * 100 / total.Value, 0, 100)}%"
                : "—";
            item.SubItems[3].Text = status;
            item.EnsureVisible();
        }
        if (IsHandleCreated && !IsDisposed)
        {
            if (InvokeRequired) BeginInvoke((Action)Update);
            else Update();
        }
    }

    private async Task DownloadFileAsync(string url, string destination)
    {
        string assetName = Path.GetFileName(destination);
        if (File.Exists(destination) && new FileInfo(destination).Length > 0)
        {
            long cachedLength = new FileInfo(destination).Length;
            UpdateAsset(assetName, cachedLength, cachedLength, "Cached");
            SetProgressDetail($"Reusing cached installer asset: {assetName}");
            return;
        }

        string partialPath = destination + ".partial";
        try
        {
            using var response = await Http.GetAsync(url, HttpCompletionOption.ResponseHeadersRead);
            response.EnsureSuccessStatusCode();
            long? totalBytes = response.Content.Headers.ContentLength;
            UpdateAsset(assetName, 0, totalBytes, "Downloading");
            await using Stream input = await response.Content.ReadAsStreamAsync();
            await using (var output = new FileStream(partialPath, FileMode.Create, FileAccess.Write,
                FileShare.None, bufferSize: 1024 * 64, useAsync: true))
            {
                byte[] buffer = new byte[1024 * 128];
                long totalRead = 0;
                int read;
                while ((read = await input.ReadAsync(buffer)) > 0)
                {
                    await output.WriteAsync(buffer.AsMemory(0, read));
                    totalRead += read;
                    if (totalBytes is > 0)
                    {
                        int percent = (int)Math.Clamp(totalRead * 100 / totalBytes.Value, 0, 100);
                        if (InvokeRequired) BeginInvoke((Action)(() => { _progressBar.Style = ProgressBarStyle.Continuous; _progressBar.Value = percent; }));
                        else { _progressBar.Style = ProgressBarStyle.Continuous; _progressBar.Value = percent; }
                    }
                    UpdateAsset(assetName, totalRead, totalBytes, "Downloading");
                    _progressDetail.Text = totalBytes is > 0
                        ? $"{assetName}: {FormatBytes(totalRead)} of {FormatBytes(totalBytes.Value)}"
                        : $"{assetName}: {FormatBytes(totalRead)} downloaded";
                }
                await output.FlushAsync();
                if (totalBytes is > 0 && output.Length != totalBytes.Value)
                    throw new IOException($"The {assetName} download was incomplete ({output.Length} of {totalBytes.Value} bytes).");
            }
            File.Move(partialPath, destination, overwrite: true);
            long completedLength = new FileInfo(destination).Length;
            UpdateAsset(assetName, completedLength, completedLength, "Downloaded");
        }
        catch
        {
            if (File.Exists(partialPath)) File.Delete(partialPath);
            throw;
        }
    }

    private static async Task VerifySha256Async(string path, string expected)
    {
        await using var stream = File.OpenRead(path);
        byte[] hash = await SHA256.HashDataAsync(stream);
        string actual = Convert.ToHexString(hash).ToLowerInvariant();
        if (!CryptographicOperations.FixedTimeEquals(
            Convert.FromHexString(actual),
            Convert.FromHexString(expected)
        ))
        {
            File.Delete(path);
            throw new InvalidOperationException(
                "The Python download did not match the official SHA-256 checksum. The file was deleted."
            );
        }
    }

    private async Task<string> RunProcessAsync(
        string executable,
        IEnumerable<string> arguments,
        string workingDirectory
    )
    {
        var startInfo = new ProcessStartInfo
        {
            FileName = executable,
            WorkingDirectory = workingDirectory,
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
        };
        foreach (string argument in arguments)
        {
            startInfo.ArgumentList.Add(argument);
        }

        // Keep pip's HTTP and wheel cache between installer runs. Raw progress
        // emits stable byte counters even when stdout/stderr are redirected.
        string pipCacheDirectory = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            Program.DataDirectoryName, "installer-cache", "pip");
        Directory.CreateDirectory(pipCacheDirectory);
        startInfo.Environment["PIP_CACHE_DIR"] = pipCacheDirectory;
        startInfo.Environment["PIP_PROGRESS_BAR"] = "raw";

        using var process = new Process { StartInfo = startInfo };
        var output = new List<string>();
        object outputLock = new();
        string? activeDownload = null;
        long? activeDownloadSize = null;
        long? pendingRawDone = null;
        long? pendingRawTotal = null;
        // pip writes download labels and raw progress to different redirected
        // streams. Serialize parsing so events cannot race or attach bytes to
        // the wrong wheel.
        object progressLock = new();

        void Capture(string? line, bool isError)
        {
            if (string.IsNullOrWhiteSpace(line)) return;

            lock (outputLock)
            {
                output.Add((isError ? "!" : "") + line);
                if (output.Count > 40) output.RemoveAt(0);
            }

            string trimmed = line.Trim();
            lock (progressLock)
            {
                // pip reports each wheel separately. Keep those assets visible instead
                // of replacing the whole installer status with opaque console output.
                int downloadMarker = trimmed.IndexOf("Downloading ", StringComparison.OrdinalIgnoreCase);
                int cachedMarker = trimmed.IndexOf("Using cached ", StringComparison.OrdinalIgnoreCase);
                int marker = downloadMarker >= 0 ? downloadMarker : cachedMarker;
                if (marker >= 0)
                {
                    bool fromCache = marker == cachedMarker;
                    string asset = trimmed[(marker + (fromCache ? "Using cached ".Length : "Downloading ".Length))..];
                    int sizeStart = asset.IndexOf(" (", StringComparison.Ordinal);
                    string assetPath = sizeStart >= 0 ? asset[..sizeStart] : asset;
                    string assetName = assetPath.Split('/').LastOrDefault() ?? assetPath;
                    string packageName = Uri.UnescapeDataString(assetName);
                    long? packageSize = null;
                    if (sizeStart >= 0)
                    {
                        Match sizeMatch = Regex.Match(asset[sizeStart..], @"\((?<n>[\d.]+)\s*(?<u>KB|MB|GB|B)\)", RegexOptions.IgnoreCase);
                        if (sizeMatch.Success)
                            packageSize = ParseAssetBytes(sizeMatch.Groups["n"].Value, sizeMatch.Groups["u"].Value);
                    }

                    if (fromCache)
                    {
                        // pip emits no byte-progress events for wheels already in
                        // its cache. Mark them complete immediately instead of
                        // leaving a misleading 0% row in the asset list.
                        UpdateAsset(packageName, packageSize ?? 1, packageSize ?? 1, "Cached");
                        activeDownload = null;
                        activeDownloadSize = null;
                        pendingRawDone = null;
                        pendingRawTotal = null;
                        SetProgressDetail($"Reusing cached package: {packageName}");
                    }
                    else
                    {
                        activeDownload = packageName;
                        activeDownloadSize = packageSize;
                        UpdateAsset(activeDownload, 0, activeDownloadSize, "Downloading");
                        SetProgressDetail($"Downloading package: {activeDownload}");
                        // stdout raw-progress events and stderr download logs use separate
                        // readers; apply a byte event that arrived before its asset label.
                        if (pendingRawDone.HasValue && pendingRawTotal.HasValue)
                        {
                            long done = pendingRawDone.Value;
                            long total = pendingRawTotal.Value;
                            activeDownloadSize = total > 0 ? total : null;
                            UpdateAsset(activeDownload, done, activeDownloadSize, "Downloading");
                            if (total > 0 && done >= total)
                            {
                                UpdateAsset(activeDownload, total, total, "Downloaded");
                                activeDownload = null;
                                activeDownloadSize = null;
                            }
                            pendingRawDone = null;
                            pendingRawTotal = null;
                        }
                    }
                }
    
                // pip raw progress format: "Progress CURRENT of TOTAL" (bytes).
                Match progress = Regex.Match(trimmed, @"^Progress\s+(?<done>\d+)\s+of\s+(?<total>\d+)$",
                    RegexOptions.IgnoreCase);
                if (progress.Success)
                {
                    long done = long.Parse(progress.Groups["done"].Value, System.Globalization.CultureInfo.InvariantCulture);
                    long total = long.Parse(progress.Groups["total"].Value, System.Globalization.CultureInfo.InvariantCulture);
                    if (activeDownload is not null)
                    {
                        activeDownloadSize = total > 0 ? total : null;
                        UpdateAsset(activeDownload, done, activeDownloadSize, "Downloading");
                        SetProgressDetail(total > 0
                            ? $"{activeDownload}: {FormatBytes(done)} of {FormatBytes(total)} ({Math.Clamp(done * 100 / total, 0, 100)}%)"
                            : $"{activeDownload}: {FormatBytes(done)} downloaded");
                        if (total > 0 && done >= total)
                        {
                            UpdateAsset(activeDownload, total, total, "Downloaded");
                            activeDownload = null;
                            activeDownloadSize = null;
                        }
                    }
                    else
                    {
                        pendingRawDone = done;
                        pendingRawTotal = total;
                    }
                }
    
                if (activeDownload is not null &&
                    (trimmed.Contains("Installing collected packages", StringComparison.OrdinalIgnoreCase) ||
                     trimmed.Contains("Successfully installed", StringComparison.OrdinalIgnoreCase)))
                {
                    UpdateAsset(activeDownload, activeDownloadSize ?? 0, activeDownloadSize, "Downloaded");
                    activeDownload = null;
                    activeDownloadSize = null;
                }
    
    
            }

            string compact = trimmed.Length > 105 ? trimmed[^105..] : trimmed;
            if (IsHandleCreated && !IsDisposed)
            {
                try { BeginInvoke((Action)(() => _status.Text = compact)); }
                catch (InvalidOperationException) { /* Window is closing. */ }
            }
        }

        process.OutputDataReceived += (_, eventArgs) => Capture(eventArgs.Data, false);
        process.ErrorDataReceived += (_, eventArgs) => Capture(eventArgs.Data, true);

        if (!process.Start())
        {
            throw new InvalidOperationException($"Could not start {Path.GetFileName(executable)}.");
        }

        process.BeginOutputReadLine();
        process.BeginErrorReadLine();
        await process.WaitForExitAsync();
        process.WaitForExit();

        if (process.ExitCode != 0)
        {
            string details;
            lock (outputLock)
            {
                details = string.Join(Environment.NewLine, output.TakeLast(18));
            }
            throw new InvalidOperationException(
                $"{Path.GetFileName(executable)} exited with code {process.ExitCode}.\n\n{details}"
            );
        }

        lock (outputLock)
        {
            return string.Join(Environment.NewLine, output);
        }
    }

    private async Task VerifyMicrosoftAuthenticodeSignatureAsync(
        string executablePath,
        string workingDirectory
    )
    {
        string powershell = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.System),
            "WindowsPowerShell",
            "v1.0",
            "powershell.exe"
        );
        string pathLiteral = "'" + Path.GetFullPath(executablePath).Replace("'", "''") + "'";
        string script =
            "$ErrorActionPreference = 'Stop'; " +
            "$signature = Get-AuthenticodeSignature -LiteralPath " + pathLiteral + "; " +
            "if ($signature.Status -ne 'Valid') { throw 'The WebView2 bootstrapper has no valid trusted Authenticode signature.' }; " +
            "if ($null -eq $signature.SignerCertificate -or $signature.SignerCertificate.Subject -notlike '*O=Microsoft Corporation*') { " +
            "throw 'The WebView2 bootstrapper is not signed by Microsoft Corporation.' }; " +
            "Write-Output 'Verified Microsoft Corporation Authenticode signature.'";

        await RunProcessAsync(
            powershell,
            new[] { "-NoProfile", "-NonInteractive", "-Command", script },
            workingDirectory
        );
    }

    private static bool IsWebView2Installed()
    {
        string[] roots =
        {
            Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86), "Microsoft", "EdgeWebView", "Application"),
            Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "Microsoft", "EdgeWebView", "Application"),
            Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Microsoft", "EdgeWebView", "Application"),
        };

        return roots.Any(root =>
            Directory.Exists(root) &&
            Directory.EnumerateDirectories(root)
                .Any(version => File.Exists(Path.Combine(version, "msedgewebview2.exe")))
        );
    }

    internal static bool IsPlanlineRunning(string installDirectory)
    {
        foreach (Process process in Process.GetProcessesByName("Planline"))
        {
            using (process)
            {
                try
                {
                    string? executable = process.MainModule?.FileName;
                    if (executable is not null &&
                        Path.GetFullPath(executable).StartsWith(
                            Path.GetFullPath(installDirectory).TrimEnd(Path.DirectorySeparatorChar) +
                            Path.DirectorySeparatorChar,
                            StringComparison.OrdinalIgnoreCase
                        ))
                    {
                        return true;
                    }
                }
                catch
                {
                    // Another user's process or a protected process is not inspectable.
                }
            }
        }
        return false;
    }

    private static void CopyExecutable(string source, string destination)
    {
        if (Path.GetFullPath(source).Equals(Path.GetFullPath(destination), StringComparison.OrdinalIgnoreCase))
        {
            return;
        }
        File.Copy(source, destination, overwrite: true);
    }

    private static void CreateStartMenuShortcuts(
        string installDirectory,
        string appExecutable,
        string uninstallerExecutable
    )
    {
        string startMenu = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.Programs),
            "Planline"
        );
        Directory.CreateDirectory(startMenu);

        CreateShortcut(
            Path.Combine(startMenu, "Planline.lnk"),
            appExecutable,
            installDirectory,
            "Planline floor-plan and OCR workspace"
        );
        CreateShortcut(
            Path.Combine(startMenu, "Uninstall Planline.lnk"),
            uninstallerExecutable,
            installDirectory,
            "Uninstall Planline"
        );
    }

    private static void CreateShortcut(string shortcutPath, string target, string workingDirectory, string description)
    {
        Type shellType = Type.GetTypeFromProgID("WScript.Shell")
            ?? throw new InvalidOperationException("Windows Script Host is unavailable for shortcut creation.");

        object shell = Activator.CreateInstance(shellType)
            ?? throw new InvalidOperationException("Could not create the Windows shortcut service.");

        object? shortcut = null;
        try
        {
            dynamic shellObject = shell;
            shortcut = shellObject.CreateShortcut(shortcutPath);
            dynamic shortcutObject = shortcut;
            shortcutObject.TargetPath = target;
            shortcutObject.WorkingDirectory = workingDirectory;
            shortcutObject.Description = description;
            shortcutObject.IconLocation = target + ",0";
            shortcutObject.Save();
        }
        finally
        {
            if (shortcut is not null && Marshal.IsComObject(shortcut))
            {
                Marshal.FinalReleaseComObject(shortcut);
            }
            if (Marshal.IsComObject(shell))
            {
                Marshal.FinalReleaseComObject(shell);
            }
        }
    }

    private static void RegisterUninstallEntry(string installDirectory, string uninstallerExecutable)
    {
        using RegistryKey key = Registry.CurrentUser.CreateSubKey(
            @"Software\Microsoft\Windows\CurrentVersion\Uninstall\Planline"
        );
        key.SetValue("DisplayName", "Planline");
        key.SetValue("DisplayVersion", Program.Version);
        key.SetValue("Publisher", "Marlu");
        key.SetValue("InstallLocation", installDirectory);
        key.SetValue("DisplayIcon", Path.Combine(installDirectory, "Planline.exe"));
        key.SetValue("UninstallString", $"\"{uninstallerExecutable}\"");
        key.SetValue("NoModify", 1, RegistryValueKind.DWord);
        key.SetValue("NoRepair", 1, RegistryValueKind.DWord);
    }

    private static long ParseAssetBytes(string value, string unit)
    {
        if (!double.TryParse(value, System.Globalization.NumberStyles.Float,
            System.Globalization.CultureInfo.InvariantCulture, out double amount)) return 0;
        double multiplier = unit.ToUpperInvariant() switch
        {
            "KB" => 1024d,
            "MB" => 1024d * 1024,
            "GB" => 1024d * 1024 * 1024,
            _ => 1d,
        };
        return (long)(amount * multiplier);
    }

    private static string FormatBytes(long bytes)
    {
        string[] units = { "B", "KB", "MB", "GB" };
        double amount = bytes;
        int unit = 0;
        while (amount >= 1024 && unit < units.Length - 1)
        {
            amount /= 1024;
            unit++;
        }
        return $"{amount:0.0} {units[unit]}";
    }
}
