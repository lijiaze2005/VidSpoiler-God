# 把整个项目的源码打成一个 zip（不含 .venv / node_modules / 构建产物 / 环境变量文件）。
#
# 用法（在仓库根目录）：
#     powershell -ExecutionPolicy Bypass -File tools\打包源码.ps1
#     powershell -ExecutionPolicy Bypass -File tools\打包源码.ps1 -Output D:\交付
#
# 为什么排除 .env / .env.local：里面是 API Key 与账号服务端地址，属于本机配置，
# 不该随代码交给别人。分发前请确认包里没有这两个文件。

param(
    [string]$Output = ""
)

$ErrorActionPreference = "Stop"

# 仓库根目录 = 本脚本所在目录的上一级
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path

if (-not $Output) {
    $Output = $root
}
if (-not (Test-Path -LiteralPath $Output -PathType Container)) {
    New-Item -ItemType Directory -Path $Output -Force | Out-Null
}
$outputDir = (Resolve-Path -LiteralPath $Output).Path

# 版本号与打包脚本同源：读 backend/app/config.py 里的 app_version
$version = "0.0.0"
$configFile = Join-Path $root "backend\app\config.py"
if (Test-Path -LiteralPath $configFile) {
    $match = Select-String -LiteralPath $configFile -Pattern 'app_version:\s*str\s*=\s*"([^"]+)"'
    if ($match) { $version = $match.Matches[0].Groups[1].Value }
}

$target = Join-Path $outputDir "VidSpoiler-完整源码-v$version.zip"

# 排除的目录（按相对路径片段匹配）与文件名
$skipDirs = @(
    "\.git\", "\.venv\", "\node_modules\", "\__pycache__\", "\.pytest_cache\",
    "\.ruff_cache\", "\dist\", "\build\", "\var\", "\release\", "\output\",
    "\.playwright-cli\", "\.tmp\", "\.workbuddy\"
)
# vendor 目录放的是第三方二进制（ffmpeg/ffprobe 各 160MB），不属于源码，
# 按 .gitignore 的约定可再获取；放进包里会让交付体积从几 MB 涨到 130MB。
# 想连二进制一起交付时，把下面这行注释掉即可。
$skipDirs += "\vendor\"
$skipNames = @(".env.local", ".env")

$files = Get-ChildItem -LiteralPath $root -Recurse -File -Force | Where-Object {
    $rel = $_.FullName.Substring($root.Length)
    $skip = $false
    foreach ($dir in $skipDirs) {
        if ($rel -like "*$dir*") { $skip = $true; break }
    }
    (-not $skip) -and
    ($skipNames -notcontains $_.Name) -and
    # 源码包自身不要被打进包里：上一次生成的 zip 还留在仓库根目录时，
    # 不排除它会让新包平白大出几十 MB。
    ($_.Extension -ne ".zip") -and
    ($_.Extension -ne ".pyc") -and
    ($_.Extension -ne ".log") -and
    ($_.FullName -ne $target)
}

Add-Type -AssemblyName System.IO.Compression.FileSystem
# ZipFile.Open(..., "Create") 遇到已存在的文件会直接抛异常，所以先删掉旧包；
# 否则第二次运行同一个 -Output 目录必定失败。
if (Test-Path -LiteralPath $target) {
    Remove-Item -LiteralPath $target -Force
}
$archive = [System.IO.Compression.ZipFile]::Open($target, "Create")
try {
    foreach ($file in $files) {
        $rel = $file.FullName.Substring($root.Length + 1) -replace "\\", "/"
        [System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
            $archive, $file.FullName, $rel, "Optimal"
        ) | Out-Null
    }
} finally {
    $archive.Dispose()
}

# 交付前自检：确认敏感文件没被打进去
$names = $files.Name
$leaked = @($names | Where-Object { $_ -in @(".env", ".env.local") })
if ($leaked.Count -gt 0) {
    Write-Warning "包内出现了配置文件：$($leaked -join '、')，请先移除再交付"
}

$size = [math]::Round((Get-Item -LiteralPath $target).Length / 1MB, 2)
Write-Host "已生成：$target"
Write-Host "文件数：$($files.Count) · 大小：$size MB"
