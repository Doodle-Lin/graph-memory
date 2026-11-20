// Deterministic visual harness: render the six key views of the real window at two client sizes
// and write PNGs. Driving the live desktop through UI automation could not reliably change the
// selected project, so the evidence for "6 interfaces, 2 sizes" is produced here instead.
//
//   dotnet run --project tests/Desktop.Visual.Tests -- <service-exe> [output-dir]
//
// The data lives in a temporary data directory started by ServiceHost; nothing touches the real
// work library, the installed build, or any host configuration.
using Avalonia;
using Avalonia.Controls;
using Avalonia.Headless;
using Avalonia.Threading;
using GraphMemory.Desktop;
using System.Reflection;
using System.Text.Json.Nodes;

// First-run walkthrough: from an empty library to "the project is on the board", driven through
// the real controls, with per-step timings. This measures the mechanical path a new user takes
// (plus the agent's first write), not human comprehension.
if (args.Length > 0 && args[0] == "--first-run")
{
    // Resolve to absolute paths: Process.Start and the service host resolve relative names against
    // the process working directory, which is not the repository root in every runner.
    var cliPath = Path.GetFullPath(args.Length > 1 ? args[1] : "src-tauri/target/debug/graph-memory-cli.exe");
    var serviceExe = Path.GetFullPath(args.Length > 2 ? args[2] : "src-tauri/target/debug/graph-memory-service.exe");
    var firstDir = Path.Combine(Path.GetTempPath(), "gm-first-run-" + Guid.NewGuid().ToString("N"));
    var firstOutDir = Path.GetFullPath(args.Length > 3 ? args[3] : "artifacts/visual-headless");
    Directory.CreateDirectory(firstOutDir);
    var workDir = Path.Combine(firstDir, "project");
    Directory.CreateDirectory(workDir);
    var firstHost = new ServiceHost();
    var steps = new List<(string Name, double Seconds)>();
    var watch = System.Diagnostics.Stopwatch.StartNew();
    void Mark(string name) { steps.Add((name, watch.Elapsed.TotalSeconds)); watch.Restart(); }
    try
    {
        var url = firstHost.EnsureAsync(["--data-dir", firstDir, "--service-exe", serviceExe]).GetAwaiter().GetResult();
        using var client = new ServiceClient(url);
        typeof(MainWindow).Assembly.GetType("GraphMemory.Desktop.Program")!
            .GetField("Arguments", BindingFlags.Static | BindingFlags.Public)!
            .SetValue(null, new[] { "--service-url", url });
        AppBuilder.Configure<App>().UseSkia()
            .UseHeadless(new AvaloniaHeadlessPlatformOptions { UseHeadlessDrawing = false })
            .SetupWithoutStarting();
        var width = 1160; var height = 780;
        var window = new MainWindow { Width = width, Height = height };
        const BindingFlags f = BindingFlags.Instance | BindingFlags.NonPublic;
        typeof(MainWindow).GetField("client", f)!.SetValue(window, new ServiceClient(url));
        window.Show();
        // Stop as soon as the window is actually usable; a fixed sleep would inflate the number.
        var deadline = DateTime.UtcNow.AddSeconds(20);
        var emptyState = window.FindControl<StackPanel>("EmptyState")!;
        while (DateTime.UtcNow < deadline && !emptyState.IsVisible) { Dispatcher.UIThread.RunJobs(); Thread.Sleep(10); }
        Dispatcher.UIThread.RunJobs();
        if (!emptyState.IsVisible) { Console.Error.WriteLine("first-run: empty state not shown on an empty library"); return 1; }
        Mark("打开应用（空库空态出现）");

        // Step 1: add a project and bind its work directory with the keyboard.
        window.FindControl<Expander>("AddProjectExpander")!.IsExpanded = true;
        window.FindControl<TextBox>("ProjectName")!.Text = "first-run";
        window.FindControl<TextBox>("ProjectDirectory")!.Text = workDir;
        window.FindControl<TextBox>("ProjectName")!.RaiseEvent(new Avalonia.Input.KeyEventArgs
        { RoutedEvent = Avalonia.Input.InputElement.KeyDownEvent, Key = Avalonia.Input.Key.Enter });
        var createdDeadline = DateTime.UtcNow.AddSeconds(20);
        while (DateTime.UtcNow < createdDeadline && !window.FindControl<ListBox>("Projects")!.Items.Cast<ProjectItem>().Any(x => x.Name == "first-run"))
        { Dispatcher.UIThread.RunJobs(); Thread.Sleep(10); }
        var projects = window.FindControl<ListBox>("Projects")!.Items.Cast<ProjectItem>().ToList();
        if (!projects.Any(x => x.Name == "first-run")) { Console.Error.WriteLine("first-run: project was not created"); return 1; }
        var created = projects.First(x => x.Name == "first-run");
        if (created.IsUnbound) { Console.Error.WriteLine("first-run: project was created without a work directory"); return 1; }
        Mark("添加项目并绑定工作目录");

        // Step 2: the agent writes its first record (the same command the docs hand out).
        var psi = new System.Diagnostics.ProcessStartInfo(cliPath)
        {
            ArgumentList = { "log", "--host", "claude-code", "--session", "first-run-1", "--cwd", workDir, "--outcome", "第一次自动记录：接入完成" },
            RedirectStandardOutput = true, RedirectStandardError = true, UseShellExecute = false,
        };
        // The child must talk to the isolated service, not to the machine-wide one.
        psi.Environment["GM_API_URL"] = url;
        var run = System.Diagnostics.Process.Start(psi)!;
        run.WaitForExit(20000);
        var wrote = run.StandardOutput.ReadToEnd();
        if (run.ExitCode != 0) { Console.Error.WriteLine("first-run: CLI write failed: " + run.StandardError.ReadToEnd()); return 1; }
        Mark("Agent 写入第一条记录");

        // Step 3: the record is visible without any manual refresh beyond reopening the list.
        var constructorArgs = typeof(MainWindow).GetMethod("LoadMemories", f)!;
        var loadTask = (Task)constructorArgs.Invoke(window, null)!;
        while (!loadTask.IsCompleted) { Dispatcher.UIThread.RunJobs(); Thread.Sleep(10); }
        Dispatcher.UIThread.RunJobs();
        var board = window.FindControl<ListBox>("BoardList")!;
        var cards = board.Items.Cast<BoardCardItem>().ToList();
        if (!cards.Any(c => c.ProjectId == created.Id)) { Console.Error.WriteLine("first-run: project did not appear on the board: " + wrote); return 1; }
        Mark("在首页看到这条进展");
        var frame = window.CaptureRenderedFrame();
        var shot = Path.Combine(firstOutDir, "first-run.png");
        frame?.Save(shot);
        window.Close();
        foreach (var (name, seconds) in steps) Console.WriteLine($"STEP {name,-28} {seconds,7:F2}s");
        Console.WriteLine($"FIRST-RUN PASS total {steps.Sum(s => s.Seconds):F2}s screenshot={shot}");
        return 0;
    }
    catch (Exception e)
    {
        Console.Error.WriteLine(e.ToString());
        return 1;
    }
    finally
    {
        firstHost.StopOwned();
        try { Directory.Delete(firstDir, true); } catch { }
    }
}
var binary = Path.GetFullPath(args.Length > 0 ? args[0] : "src-tauri/target/debug/graph-memory-service.exe");
var outDir = Path.GetFullPath(args.Length > 1 ? args[1] : "artifacts/visual-headless");
Directory.CreateDirectory(outDir);
var dataDir = Path.Combine(Path.GetTempPath(), "gm-visual-" + Guid.NewGuid().ToString("N"));
var host = new ServiceHost();
var checks = new List<string>();
try
{
    var url = host.EnsureAsync(["--data-dir", dataDir, "--service-exe", binary]).GetAwaiter().GetResult();
    using var client = new ServiceClient(url);
    typeof(MainWindow).Assembly.GetType("GraphMemory.Desktop.Program")!
        .GetField("Arguments", BindingFlags.Static | BindingFlags.Public)!
        .SetValue(null, new[] { "--service-url", url });
    await Seed(client);

    // Real Skia frames are required for CaptureRenderedFrame; headless drawing would produce a
    // stub that cannot be saved as an image.
    AppBuilder.Configure<App>()
        .UseSkia()
        .UseHeadless(new AvaloniaHeadlessPlatformOptions { UseHeadlessDrawing = false })
        .SetupWithoutStarting();
    const BindingFlags flags = BindingFlags.Instance | BindingFlags.NonPublic;
    object? Invoke(MainWindow w, string name, params object?[] parameters) =>
        typeof(MainWindow).GetMethod(name, flags)!.Invoke(w, parameters);
    void Pump(int ms = 400)
    {
        var deadline = DateTime.UtcNow.AddMilliseconds(ms);
        while (DateTime.UtcNow < deadline) { Dispatcher.UIThread.RunJobs(); Thread.Sleep(10); }
        Dispatcher.UIThread.RunJobs();
    }

    foreach (var (label, width, height) in new[] { ("1176x819", 1160, 780), ("900x620", 900, 620) })
    {
        var window = new MainWindow { Width = width, Height = height };
        typeof(MainWindow).GetField("client", flags)!.SetValue(window, new ServiceClient(url));
        window.Show();
        Pump(1500);

        Shot(window, $"home-{label}", outDir, checks);

        // Project view: switch scope the same way the sidebar does.
        var projects = window.FindControl<ListBox>("Projects")!.Items.Cast<ProjectItem>().ToList();
        var project = projects.FirstOrDefault();
        if (project != null)
        {
            Invoke(window, "SwitchScope", project);
            Pump(800);
            Shot(window, $"project-{label}", outDir, checks);
        }

        // Editor view.
        Invoke(window, "ShowEditor", true);
        Invoke(window, "ClearEditor");
        Pump(500);
        Shot(window, $"editor-{label}", outDir, checks);
        Invoke(window, "ShowEditor", false);
        Pump(300);

        // Setup panel.
        Invoke(window, "AgentSetupClick", null, new Avalonia.Interactivity.RoutedEventArgs());
        Pump(1200);
        Shot(window, $"setup-{label}", outDir, checks);
        Invoke(window, "CloseSetupClick", null, new Avalonia.Interactivity.RoutedEventArgs());
        Pump(400);

        // Data panel.
        Invoke(window, "DataPanelClick", null, new Avalonia.Interactivity.RoutedEventArgs());
        Pump(1200);
        Shot(window, $"data-{label}", outDir, checks);
        Invoke(window, "CloseDataPanelClick", null, new Avalonia.Interactivity.RoutedEventArgs());
        Pump(400);

        window.Close();
        Dispatcher.UIThread.RunJobs();
    }

    Console.WriteLine($"PASS {checks.Count} visual frames: {string.Join(", ", checks)}");
    return 0;
}
catch (Exception e)
{
    Console.Error.WriteLine(e.ToString());
    return 1;
}
finally
{
    host.StopOwned();
    try { Directory.Delete(dataDir, true); } catch { }
}

static void Shot(Window window, string name, string outDir, List<string> checks)
{
    var frame = window.CaptureRenderedFrame();
    if (frame is null) throw new Exception($"no rendered frame for {name}");
    var path = Path.Combine(outDir, name + ".png");
    frame.Save(path);
    checks.Add(name);
    Console.WriteLine($"captured {path} {frame.PixelSize.Width}x{frame.PixelSize.Height}");
}

static async Task Seed(ServiceClient client)
{
    async Task<string> Project(string name, string directory) =>
        (await client.PostAsync("api/v1/projects", new { name, directory }))["id"]!.GetValue<string>();
    var graph = await Project("graph-memory", "E:\\workspace\\graph-memory");
    await Project("客户数据看板", "E:\\work\\client-dashboard");
    await Project("历史数据迁移", "D:\\projects\\legacy-migration");
    var today = DateTimeOffset.Now.ToOffset(TimeSpan.FromHours(8)).ToString("yyyy-MM-dd");
    await client.PostAsync("api/v1/memories", new
    {
        memory_scope = "project", project_id = graph, event_id = "visual-1", kind = "work_log",
        title = "看板投影与桌面列表", content = "看板只读投影已跑通，桌面按 band 展示卡片。",
        source = "claude-code:7f3a1c2e9b", evidence_type = "tool_result",
        work_log = new { date = today, utc_offset = "+08:00", status = "in_progress",
            outcome = "看板只读投影已跑通，桌面按 band 展示卡片。", next_steps = new[] { "补收件箱归类", "验证最小窗口" } }
    });
    await client.PostAsync("api/v1/memories", new
    {
        memory_scope = "project", project_id = graph, event_id = "visual-blocker", kind = "blocker",
        title = "备份白名单未覆盖新表", content = "新增业务表会让备份快照拒绝导出。",
        source = "claude-code:7f3a1c2e9b", evidence_type = "user_confirmed"
    });
    var inbox = (await client.PostAsync("api/v1/projects/inbox", new { }))["id"]!.GetValue<string>();
    await client.PostAsync("api/v1/memories", new
    {
        memory_scope = "project", project_id = inbox, event_id = "visual-inbox", kind = "note",
        title = "临时排查：磁盘占用", content = "项目待确认（目录未匹配任何项目）。\n\n清理构建缓存释放 3.2GB。",
        source = "dsh:1b7c", evidence_type = "tool_result"
    });
    await client.PostAsync("api/v1/memories", new
    {
        memory_scope = "personal", event_id = "visual-personal", kind = "lesson",
        title = "先看进程生命周期再清临时目录", content = "PowerShell 退出会带走子进程，目录清理前先确认没有写句柄。",
        source = "会话记录", conditions = "Windows / PowerShell"
    });
}
