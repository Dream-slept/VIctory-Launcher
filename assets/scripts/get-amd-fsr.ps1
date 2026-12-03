# Fetches the AMD files FSR 3 frame generation needs (about 30 MB) from AMD's own GitHub (the FidelityFX SDK,
# GPUOpen-LibrariesAndSDKs/FidelityFX-SDK) into a fidelityfx folder: by default amd-sdk\FidelityFX\bin here
# (git-ignored), where scripts\play-foxhound.ps1 looks for them; `victory get-fsr` names one under
# %LOCALAPPDATA%\victory. They are AMD's, under AMD's licence (saved beside them: read it); this repository does
# not carry them, so each person gets them from AMD directly. Each file is checked against the SHA-256 of the
# copy this fork was tested with, and the game loads them only with AMD's valid signature.
param(
    [string]$Tag = 'v2.4.0',
    [string]$To = '',
    [string]$ProgressFile = ''
)
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
$bin = if ($To) { $To } else { Join-Path (Resolve-Path (Join-Path $PSScriptRoot '..')).Path 'amd-sdk\FidelityFX\bin' }
$base = "https://raw.githubusercontent.com/GPUOpen-LibrariesAndSDKs/FidelityFX-SDK/$Tag/Kits/FidelityFX"
# What the game loads, and the SHA-256 of the copies tested (FidelityFX SDK v2.4.0).
$files = [ordered]@{
    'amd_fidelityfx_loader_dx12.dll'          = 'E2191D3C0828BE45EB8AFFD4E3EC0378F2293ADC345B772A7170EDCF3B021ECB'
    'amd_fidelityfx_framegeneration_dx12.dll' = 'E6843252F58B0341A0D80F6A20BC0D840643EE95BC48C22CAC08745344577BB6'
}

# 进度回传：启动器读取该 JSON 显示进度条与速度（不传 -ProgressFile 时只在控制台输出）
$script:PG = $ProgressFile

function Save-P($pct, $speed, $recv, $total, $stage, $done, $ok, $msg) {
    if (-not $script:PG) { return }
    try {
        @{ pct = [math]::Round([double]$pct, 1); speed = [long]$speed; recv = [long]$recv; total = [long]$total
           stage = [string]$stage; done = [bool]$done; ok = [bool]$ok; msg = [string]$msg } |
            ConvertTo-Json -Compress | Set-Content -LiteralPath $script:PG -Encoding UTF8
    } catch { }
}

function Get-Sha([string]$p) {
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        $fs = [IO.File]::Open($p, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
        try { return ([BitConverter]::ToString($sha.ComputeHash($fs))).Replace('-', '').ToLower() }
        finally { $fs.Dispose() }
    }
    finally { $sha.Dispose() }
}

# 下载：优先 curl.exe（能跟随跳转、走系统代理、失败自动重试），按 .part 文件大小轮询出进度与速度；
# 没有 curl 时退回 .NET 流式下载（同样回传进度）。
function Invoke-Download([string]$Url, [string]$Out, [string]$Label, [double]$BasePct, [double]$SpanPct) {
    $part = "$Out.part"
    New-Item -ItemType Directory -Force (Split-Path $part) | Out-Null
    Remove-Item -LiteralPath $part -Force -ErrorAction SilentlyContinue
    try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch { }
    $lastErr = ''
    for ($attempt = 1; $attempt -le 2; $attempt++) {
        try {
            $req = [Net.HttpWebRequest]::Create($Url)
            $req.Timeout = 30000
            $req.ReadWriteTimeout = 60000
            $req.UserAgent = 'victory-launcher'
            $req.AllowAutoRedirect = $true
            $resp = $req.GetResponse()
            $total = $resp.ContentLength
            $rs = $resp.GetResponseStream()
            $fs = [IO.File]::Create($part)
            $buf = New-Object byte[] 131072
            $done = 0
            $lastT = 0
            $lastB = 0
            $speed = 0.0
            $sw = [Diagnostics.Stopwatch]::StartNew()
            try {
                while (($read = $rs.Read($buf, 0, $buf.Length)) -gt 0) {
                    $fs.Write($buf, 0, $read)
                    $done += $read
                    $ms = $sw.ElapsedMilliseconds
                    if (($ms - $lastT) -ge 300) {
                        $dt = ($ms - $lastT) / 1000.0
                        if ($dt -gt 0) {
                            $inst = ($done - $lastB) / $dt
                            if ($speed -gt 0) { $speed = 0.65 * $speed + 0.35 * $inst } else { $speed = $inst }
                        }
                        $lastT = $ms
                        $lastB = $done
                        $frac = 0.0
                        if ($total -gt 0) { $frac = [math]::Min(1.0, $done / $total) }
                        Save-P ($BasePct + $SpanPct * $frac) $speed $done $total ("正在下载 " + $Label + "…") $false $false ''
                    }
                }
            }
            finally {
                $fs.Close()
                $rs.Close()
                $resp.Close()
            }
            return
        }
        catch {
            $lastErr = $_.Exception.Message
            Remove-Item -LiteralPath $part -Force -ErrorAction SilentlyContinue
            if ($attempt -lt 2) { Start-Sleep -Seconds 2 }
        }
    }
    throw "下载失败：$lastErr"
}

try {
    Save-P 0 0 0 0 '准备下载…' $false $false ''
    New-Item -ItemType Directory -Force $bin | Out-Null
    $n = $files.Count + 1   # 两个 DLL + 授权文本
    $i = 0
    foreach ($name in $files.Keys) {
        $to = Join-Path $bin $name
        if ((Test-Path $to) -and ((Get-Sha $to) -eq $files[$name].ToLower())) {
            Write-Host "  $name already there"
            $i++
            continue
        }
        # 2026-11-29 国内实测 gh-proxy.com 最快；ghfast.top 次之；gh-proxy.org 兜底。
        $urls = @("https://gh-proxy.com/$base/signedbin/$name",
                  "https://gh-proxy.org/$base/signedbin/$name",
                  "https://ghfast.top/$base/signedbin/$name",
                  "$base/signedbin/$name")
        $lastErr = ''
        $got = $false
        foreach ($u in $urls) {
            try {
                Invoke-Download $u $to $name (($i / $n) * 100) (100 / $n)
                $got = $true
                break
            } catch {
                $lastErr = $_.Exception.Message
                Remove-Item "$to.part" -Force -ErrorAction SilentlyContinue
            }
        }
        if (-not $got) { throw "AMD FSR3 $name 下载失败：$lastErr" }
        $hash = Get-Sha "$to.part"
        if ($hash -ne $files[$name].ToLower()) {
            Remove-Item "$to.part" -Force
            throw "$name is not the file this build was tested with (SHA-256 $hash); not kept"
        }
        try {
            $sig = Get-AuthenticodeSignature -LiteralPath "$to.part"
            if ($sig.Status -ne 'Valid' -or [string]$sig.SignerCertificate.Subject -notmatch 'Advanced Micro Devices') {
                throw 'not a valid AMD signature'
            }
        } catch {
            Remove-Item "$to.part" -Force
            throw "$name did not pass the AMD signature check: $($_.Exception.Message)"
        }
        Move-Item "$to.part" $to -Force
        $len = (Get-Item $to).Length
        Write-Host ("  {0}  {1}" -f $name, $(if ($len -ge 1MB) { '{0:N1} MB' -f ($len / 1MB) } else { '{0:N0} KB' -f ($len / 1KB) }))
        $i++
    }
    try {
        $licTo = Join-Path $bin 'amd-fidelityfx-license.md'
        Invoke-Download "$base/docs/license.md" $licTo '授权文本' (($i / $n) * 100) (100 / $n)
        Move-Item "$licTo.part" $licTo -Force
        Write-Host "  licence: $licTo"
    } catch { Write-Host "  (AMD's licence text could not be fetched: $($_.Exception.Message))" }
    Save-P 100 0 0 0 '完成' $true $true ''
    Write-Host ''
    Write-Host 'Done. They are used from the next start.'
}
catch {
    Save-P 0 0 0 0 '失败' $true $false $_.Exception.Message
    Write-Host "FAILED: $($_.Exception.Message)"
    exit 1
}
