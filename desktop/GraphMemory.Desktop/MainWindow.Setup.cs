using Avalonia.Controls;
using Avalonia.Interactivity;
using System.Diagnostics;
using System.Text.Json.Nodes;

namespace GraphMemory.Desktop;
public partial class MainWindow {
    SetupPlan? setupPlan;
    bool setupInitializing;
    void SetupTargetChanged(object? sender, SelectionChangedEventArgs e) {
        if(setupInitializing || this.FindControl<TextBox>("SetupPath")==null)return;
        if(Find<ComboBox>("SetupTarget").SelectedItem is AgentTarget target)Set("SetupPath",target.Path);
        InvalidateSetup();
    }
    void SetupPathChanged(object? sender, TextChangedEventArgs e) { if(this.FindControl<TextBlock>("SetupStatus")!=null)InvalidateSetup(); }
    void InvalidateSetup() {
        setupPlan=null;Find<Button>("InstallAgentButton").IsEnabled=false;Find<Button>("UndoSetupButton").IsEnabled=false;
        Find<TextBlock>("SetupStatus").Text="点击检测配置，确认接入位置。";
    }
    async void AgentSetupClick(object? s,RoutedEventArgs e)=>await Run(async()=>{
        SetHomeChrome(false);ShowEditor(false);Find<Grid>("HomePanel").IsVisible=false;Find<Border>("SetupPanel").IsVisible=true;switching=true;Find<ListBox>("Projects").SelectedItem=null;switching=false;Find<Button>("PersonalButton").Classes.Set("scopeSelected",false);
        if(Find<ComboBox>("SetupTarget").ItemsSource==null) {
            setupInitializing=true;Find<ComboBox>("SetupTarget").ItemsSource=AgentSetupService.Targets();Find<ComboBox>("SetupTarget").SelectedIndex=0;setupInitializing=false;
            Set("SetupPath",((AgentTarget)Find<ComboBox>("SetupTarget").SelectedItem!).Path);
        }
        await InspectSetup();
    });
    void CloseSetupClick(object? s,RoutedEventArgs e){if(busy)return;SetHomeChrome(true);Find<Border>("SetupPanel").IsVisible=false;Find<Grid>("HomePanel").IsVisible=true;}
    // 桌面只把命令拼对；宿主的 hooks / 指令仍由用户自己贴——不替用户改宿主。
    string HookHostName()=>(Find<ComboBox>("SetupTarget").SelectedItem as AgentTarget)?.Name switch{
        "Claude Code"=>"claude-code","Codex"=>"codex","Hermes 命令行"=>"hermes","Hermes 桌面版"=>"hermes-desktop",_=>"shell"};
    string HookScript()=>Path.Combine(AppContext.BaseDirectory,"graph-memory-hook.ps1");
    string OneLineScript()=>Path.Combine(AppContext.BaseDirectory,"graph-memory-log.ps1");
    internal string BuildHookCommand(){
        var script=HookScript();
        // The command must point at the service this window is talking to; otherwise a desktop
        // started with --service-url hands out a command that writes into the default library.
        var target=string.IsNullOrWhiteSpace(serviceUrl)?"":" -ServiceUrl \"" + serviceUrl + "\"";
        return $"powershell -NoProfile -ExecutionPolicy Bypass -File \"{script}\" -HostName {HookHostName()} -Outcome \"<本次结论>\" -Cwd \"<工作目录>\" -Session \"<会话标识>\"{target}";
    }
    internal string BuildOneLineCommand(){
        var script=OneLineScript();
        var target=string.IsNullOrWhiteSpace(serviceUrl)?"":" -ServiceUrl \"" + serviceUrl + "\"";
        // Always state the working directory: attribution depends on it, and a command without it
        // silently lands in the inbox when run from anywhere else.
        var cwd=project is {IsUnbound:false}
            ? " -Cwd \"" + PathText.Pretty(project.Directory) + "\""
            : " -Cwd \"<项目的工作目录>\"";
        return $"powershell -NoProfile -ExecutionPolicy Bypass -File \"{script}\" -Outcome \"<本次结论>\"{cwd}{target}";
    }
    async void CopyHookCommandClick(object? s,RoutedEventArgs e)=>await Run(async()=>{
        if(Clipboard==null)throw new InvalidOperationException("剪贴板不可用，请手动复制下方命令。");
        if(!File.Exists(HookScript()))throw new InvalidOperationException("安装目录里没有 graph-memory-hook.ps1，请使用完整安装目录；也可以用“复制一行式命令”。");
        var text=BuildHookCommand();
        await Clipboard.SetTextAsync(text);
        Find<TextBlock>("HookHint").Text="已复制。放到宿主的回合结束事件里：Claude Code 用 Stop hook（payload 由 stdin 传入时可省略这些参数），其他工具在自己的收尾步骤里执行。桌面不会替你改宿主配置。";
        ShowCopied("CopyHookCommandButton");
        StatusMessage("hook 命令已复制；是否自动写入取决于宿主是否真的执行这条命令。");
    });
    async void CopyOneLineCommandClick(object? s,RoutedEventArgs e)=>await Run(async()=>{
        if(Clipboard==null)throw new InvalidOperationException("剪贴板不可用，请手动复制下方命令。");
        if(!File.Exists(OneLineScript()))throw new InvalidOperationException("安装目录里没有 graph-memory-log.ps1，请使用完整安装目录。");
        var text=BuildOneLineCommand();
        await Clipboard.SetTextAsync(text);
        Find<TextBlock>("HookHint").Text="已复制。这是最小写入命令：宿主、会话与工作目录会自动推断，只需填本次结论。请在你绑定的那个工作目录里执行它，否则记录会进未归属收件箱。适合 Codex、DSH、ZCode 或任何能执行命令的工具。";
        ShowCopied("CopyOneLineCommandButton");
        StatusMessage("一行式命令已复制。");
    });
    async Task InspectSetup() {
        setupPlan=null;
        Find<Button>("InstallAgentButton").IsEnabled=false;Find<Button>("UndoSetupButton").IsEnabled=false;
        var target=Find<ComboBox>("SetupTarget").SelectedItem as AgentTarget ?? throw new InvalidOperationException("请选择 Agent。");
        var path=Text("SetupPath");
        var info=await Api().GetAsync("api/service");
        if(!Equals(Find<ComboBox>("SetupTarget").SelectedItem,target)||Text("SetupPath")!=path)return;
        var plan=AgentSetupService.Inspect(target with {Path=path},Path.Combine(AppContext.BaseDirectory,"mcp_server.exe"),Path.Combine(AppContext.BaseDirectory,"graph-memory-service.exe"),info["data_dir"]!.GetValue<string>());
        setupPlan=plan;
        Find<TextBlock>("SetupStatus").Text=!plan.Changed?"配置已就绪。宿主是否实际调用，请查看首页调用记录。":$"{(plan.Before==null?"将创建配置":"已找到配置，写入前自动备份")}。{(plan.Replaced.Length>0?$"将替换 {plan.Replaced.Length} 个旧记忆入口。":"将写入 Graph Memory v1 的配置。")}";
        Find<Button>("InstallAgentButton").IsEnabled=plan.Changed;
        Find<Button>("UndoSetupButton").IsEnabled=AgentSetupService.LastReceipt(plan.Path)!=null;
    }
    async void DetectSetupClick(object? s,RoutedEventArgs e)=>await Run(InspectSetup);
    // 一键装上自动写入：调同一个安装器（scripts/install-host-hooks.ps1），不在这里重写一遍逻辑。
    // 它会先备份、失败一个字节不改，并且可以用下面的按钮原样卸载。
    async void AutoWriteInstallClick(object? s,RoutedEventArgs e)=>await RunHostInstaller(apply: true);
    async void AutoWriteUndoClick(object? s,RoutedEventArgs e)=>await RunHostInstaller(apply: false);
    async Task RunHostInstaller(bool apply){
        var installer=Path.Combine(AppContext.BaseDirectory,"install-host-hooks.ps1");
        if(!File.Exists(installer)){
            Find<TextBlock>("SetupStatus").Text="这个安装里没有带上 install-host-hooks.ps1（旧版本），请先升级安装，或按“复制 hook 命令”手动接入。";
            return;
        }
        Find<TextBlock>("SetupStatus").Text=apply?"正在写入 Claude Code / Codex 的钩子配置（会先备份）…":"正在撤销自动写入…";
        var start=new ProcessStartInfo("powershell.exe"){UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true,RedirectStandardError=true,
            StandardOutputEncoding=new System.Text.UTF8Encoding(false),StandardErrorEncoding=new System.Text.UTF8Encoding(false)};
        foreach(var arg in new[]{"-NoProfile","-ExecutionPolicy","Bypass","-File",installer,"-HookScript",Path.Combine(AppContext.BaseDirectory,"graph-memory-hook.ps1"),
                  "-Hosts","claude,codex"})start.ArgumentList.Add(arg);
        if(!string.IsNullOrWhiteSpace(serviceUrl)){start.ArgumentList.Add("-ServiceUrl");start.ArgumentList.Add(serviceUrl);}
        start.ArgumentList.Add(apply?"-Apply":"-Uninstall");
        using var process=Process.Start(start)??throw new InvalidOperationException("无法启动安装器。");
        var output=await process.StandardOutput.ReadToEndAsync()+await process.StandardError.ReadToEndAsync();
        await process.WaitForExitAsync();
        await LoadHostActivity();
        var lines=output.Split('\n').Select(l=>l.TrimEnd()).Where(l=>l.Length>0).TakeLast(6);
        Find<TextBlock>("SetupStatus").Text=(process.ExitCode==0
            ? (apply?"已装上自动写入。":"已撤销自动写入。")+"\n"
            : $"安装器返回 {process.ExitCode}，未完成。\n")+string.Join("\n",lines);
        if(process.ExitCode!=0)Find<TextBlock>("SetupStatus").Text+="\n如果提示钩子未信任，请在宿主里批准一次；详细原因见 %LOCALAPPDATA%\\GraphMemory\\hook-failures\\debug.log（设置 GM_HOOK_DEBUG=1 后）。";
    }
    async void InstallAgentClick(object? s,RoutedEventArgs e)=>await Run(async()=>{
        if(setupPlan==null)throw new InvalidOperationException("请先检测配置。");
        var receipt=AgentSetupService.Apply(setupPlan);
        await InspectSetup();
        Find<TextBlock>("SetupStatus").Text=receipt==null?"配置已就绪，无需重复写入。":$"已接入，{(receipt.Existed?"原配置已备份":"可撤销本次创建")}。请在宿主中重载 MCP 或重启宿主。";
    });
    async void UndoSetupClick(object? s,RoutedEventArgs e)=>await Run(async()=>{
        var receipt=AgentSetupService.LastReceipt(Text("SetupPath")) ?? throw new InvalidOperationException("没有可安全恢复的配置；接入后可能已被其他程序修改。");
        AgentSetupService.Restore(receipt);await InspectSetup();Find<TextBlock>("SetupStatus").Text="已恢复接入前的配置。请重载宿主的 MCP 配置。";
    });
    async void VerifyAgentClick(object? s,RoutedEventArgs e)=>await Run(async()=>{
        Find<TextBlock>("SetupStatus").Text="正在测试本地 MCP 组件…";
        var info=await Api().GetAsync("api/service");
        var utf8=new System.Text.UTF8Encoding(false);
        var start=new ProcessStartInfo(Path.Combine(AppContext.BaseDirectory,"mcp_server.exe")){UseShellExecute=false,CreateNoWindow=true,RedirectStandardInput=true,RedirectStandardOutput=true,RedirectStandardError=true,StandardInputEncoding=utf8,StandardOutputEncoding=utf8,StandardErrorEncoding=utf8};
        foreach(var key in start.Environment.Keys.Where(k=>k.StartsWith("GM_",StringComparison.Ordinal)).ToArray())start.Environment.Remove(key);
        start.Environment["GM_MEMORY_V1"]="1";start.Environment["GM_SERVICE_DIR"]=info["data_dir"]!.GetValue<string>();start.Environment["GM_SERVICE_EXE"]=Path.Combine(AppContext.BaseDirectory,"graph-memory-service.exe");
        using var process=Process.Start(start)??throw new InvalidOperationException("无法启动 MCP 组件。");
        var output=process.StandardOutput.ReadToEndAsync();var errors=process.StandardError.ReadToEndAsync();
        try {
            await process.StandardInput.WriteLineAsync("{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"initialize\",\"params\":{}}");
            await process.StandardInput.WriteLineAsync("{\"jsonrpc\":\"2.0\",\"id\":2,\"method\":\"tools/list\"}");process.StandardInput.Close();
            await process.WaitForExitAsync().WaitAsync(TimeSpan.FromSeconds(15));
            var lines=(await output).Split('\n',StringSplitOptions.RemoveEmptyEntries).Select(x=>JsonNode.Parse(x)!).ToList();
            var list=lines.Single(x=>x["id"]?.GetValue<int>()==2)["result"]?["tools"]?.AsArray();
            var expected=new HashSet<string>{"memory_projects","memory_search","memory_context","memory_write","memory_update"};
            if(process.ExitCode!=0||list==null||!expected.SetEquals(list.Select(x=>x!["name"]!.GetValue<string>())))throw new InvalidOperationException("MCP 工具列表异常，请检查发布组件。");
            Find<TextBlock>("SetupStatus").Text="本地组件测试通过，提供 5 个记忆工具。这不代表所选宿主已加载；请在宿主中开始新会话并查看调用记录。";
        } catch {Find<TextBlock>("SetupStatus").Text="本地组件测试失败，请检查组件与服务后重试。";throw;}
        finally {if(!process.HasExited)process.Kill();await errors;}
    });
}
