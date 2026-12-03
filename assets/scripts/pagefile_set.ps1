# V1.9.42 页面文件检查/设置脚本。
# 只由启动器以管理员身份调用；普通检查不需要提权。
param(
  [ValidateSet('inspect','apply','rollback')]
  [string]$Action = 'inspect',
  [string]$Target = '',
  [int]$InitialMB = 20480,
  [int]$MaxMB = 20480,
  [ValidateSet('add','extend','remove_hdd','replace_all')]
  [string]$Mode = 'replace_all',
  [string]$BackupFile = '',
  [string]$ResultFile = '',
  [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}

$regPath = 'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management'

function Test-Admin {
  try {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    $p = New-Object Security.Principal.WindowsPrincipal($id)
    return $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
  } catch { return $false }
}

function Get-AutoManaged {
  try {
    $cs = Get-CimInstance Win32_ComputerSystem -ErrorAction Stop
    return [bool]$cs.AutomaticManagedPagefile
  } catch { return $null }
}

function Get-PagingRaw {
  try {
    $v = (Get-ItemProperty -Path $regPath -Name PagingFiles -ErrorAction Stop).PagingFiles
    if ($null -eq $v) { return @() }
    return @($v | Where-Object { $_ -and "$_".Trim() })
  } catch { return @() }
}

function Get-DriveLetter([string]$path) {
  if ($path -match '^\s*([A-Za-z]):') { return ($matches[1].ToUpper() + ':') }
  return ''
}

function Get-MediaKind($disk) {
  $m = "$($disk.MediaType)".ToUpper()
  $b = "$($disk.BusType)".ToUpper()
  if ($m -match 'SSD' -or $b -eq 'NVMe') { return 'SSD' }
  if ($m -match 'HDD' -or $m -match 'HARD') { return 'HDD' }
  return 'Unknown'
}

function Get-AllVolumes {
  $out = @()
  try {
    foreach ($vol in @(Get-Volume -ErrorAction SilentlyContinue)) {
      if (-not $vol.DriveLetter) { continue }
      $dt = "$($vol.DriveType)"
      if ($dt -and $dt -ne 'Fixed') { continue }
      $letter = "$($vol.DriveLetter)".Substring(0, 1).ToUpper()
      try {
        $part = Get-Partition -DriveLetter $letter -ErrorAction Stop
        $disk = Get-Disk -Number $part.DiskNumber -ErrorAction Stop
      } catch { continue }
      $bus = "$($disk.BusType)".ToUpper()
      $internal = $bus -in @('NVME','SATA','RAID','SCSI')
      $media = Get-MediaKind $disk
      $fs = "$($vol.FileSystemType)"
      $free = [math]::Round($vol.SizeRemaining / 1GB, 1)
      $reasons = @()
      $warnings = @()
      if ($fs -ne 'NTFS') { $reasons += "不是 NTFS（$fs）" }
      if (-not $internal) { $reasons += "无法确认是内置盘（BusType=$bus）" }
      if ($bus -eq 'USB') { $reasons += '是 USB，不接受移动盘' }
      if ($media -ne 'SSD') {
        $warnings += "机械盘/未知介质：速度较慢，可能更卡（允许选择）"
      }
      $selectable = ($fs -eq 'NTFS' -and $internal -and $bus -ne 'USB' -and $free -ge 22)
      $out += [pscustomobject]@{
        drive = "${letter}:"; root = "${letter}:\"
        filesystem = $fs; free_gb = $free
        size_gb = [math]::Round($vol.Size / 1GB, 1)
        media = $media; bus = $bus; internal = $internal
        disk_number = [int]$disk.Number
        is_system = [bool]$disk.IsSystem; is_boot = [bool]$disk.IsBoot
        partition_style = "$($disk.PartitionStyle)"
        eligible = ($selectable -and $media -eq 'SSD')
        selectable = $selectable
        recommended = ($selectable -and $media -eq 'SSD')
        warnings = @($warnings)
        reasons = @($reasons)
      }
    }
  } catch {}
  return @($out)
}

function Get-UsageList {
  $out = @()
  try {
    foreach ($u in @(Get-CimInstance Win32_PageFileUsage -ErrorAction SilentlyContinue)) {
      $out += [pscustomobject]@{
        name = [string]$u.Name
        allocated_mb = [int]$u.AllocatedBaseSize
        peak_mb = [int]$u.PeakUsage
      }
    }
  } catch {}
  return @($out)
}

function Get-CurrentSettings {
  $out = @()
  try {
    foreach ($s in @(Get-CimInstance Win32_PageFileSetting -ErrorAction SilentlyContinue)) {
      $out += [pscustomobject]@{
        name = [string]$s.Name; initial_mb = [int]$s.InitialSize;
        maximum_mb = [int]$s.MaximumSize
      }
    }
  } catch {}
  if (-not $out) {
    foreach ($line in (Get-PagingRaw)) {
      $p = "$line".Trim() -split '\s+'
      if ($p.Count -ge 1) {
        $out += [pscustomobject]@{
          name = $p[0]
          initial_mb = $(if ($p.Count -ge 2) { [int]$p[1] } else { 0 });
          maximum_mb = $(if ($p.Count -ge 3) { [int]$p[2] } else { 0 })
        }
      }
    }
  }
  return @($out)
}

function Get-VolumeMap {
  $map = @{}
  foreach ($v in @(Get-AllVolumes)) { $map[$v.drive] = $v }
  return $map
}

function Get-PageEntries($raw, $settings, $usage, $volMap) {
  $map = @{}
  foreach ($s in @($settings)) {
    $name = "$($s.name)".Trim()
    if (-not $name) { continue }
    $key = $name.ToLower()
    $d = Get-DriveLetter $name
    $v = $volMap[$d]
    $map[$key] = [pscustomobject]@{
      name = $name; drive = $d; initial_mb = [int]$s.initial_mb;
      maximum_mb = [int]$s.maximum_mb; allocated_mb = 0;
      media = $(if ($v) { $v.media } else { 'Unknown' });
      bus = $(if ($v) { $v.bus } else { '' });
      internal = $(if ($v) { [bool]$v.internal } else { $false });
      system_managed = ([int]$s.initial_mb -eq 0 -and [int]$s.maximum_mb -eq 0)
    }
  }
  foreach ($line in @($raw)) {
    $p = "$line".Trim() -split '\s+'
    if ($p.Count -lt 1) { continue }
    $name = "$($p[0])".Trim()
    $key = $name.ToLower()
    $im = $(if ($p.Count -ge 2) { [int]$p[1] } else { 0 })
    $mx = $(if ($p.Count -ge 3) { [int]$p[2] } else { 0 })
    if (-not $map.ContainsKey($key)) {
      $d = Get-DriveLetter $name
      $v = $volMap[$d]
      $map[$key] = [pscustomobject]@{
        name = $name; drive = $d; initial_mb = $im; maximum_mb = $mx;
        allocated_mb = 0; media = $(if ($v) { $v.media } else { 'Unknown' });
        bus = $(if ($v) { $v.bus } else { '' });
        internal = $(if ($v) { [bool]$v.internal } else { $false });
        system_managed = ($im -eq 0 -and $mx -eq 0)
      }
    }
  }
  foreach ($u in @($usage)) {
    $name = "$($u.name)".Trim()
    if (-not $name) { continue }
    $key = $name.ToLower()
    if ($map.ContainsKey($key)) {
      $map[$key].allocated_mb = [math]::Max([int]$map[$key].allocated_mb, [int]$u.allocated_mb)
    } else {
      $d = Get-DriveLetter $name
      $v = $volMap[$d]
      $map[$key] = [pscustomobject]@{
        name = $name; drive = $d; initial_mb = 0; maximum_mb = 0;
        allocated_mb = [int]$u.allocated_mb;
        media = $(if ($v) { $v.media } else { 'Unknown' });
        bus = $(if ($v) { $v.bus } else { '' });
        internal = $(if ($v) { [bool]$v.internal } else { $false });
        system_managed = $true
      }
    }
  }
  return @($map.Values)
}

function Test-TargetDisk($d, [int]$needMB) {
  $reasons = @()
  if ($d.filesystem -ne 'NTFS') { $reasons += "目标盘不是 NTFS（$($d.filesystem)）" }
  if ($d.bus -eq 'USB') { $reasons += '目标盘是 USB，不接受移动盘' }
  if (-not $d.internal) { $reasons += "无法确认是内置盘（BusType=$($d.bus)）" }
  $needGb = [math]::Ceiling(($needMB / 1024.0) * 10) / 10 + 2
  if ($d.free_gb -lt $needGb) { $reasons += "剩余空间不足 ${needGb} GB（$($d.free_gb) GB）" }
  return $reasons
}

function New-Backup($file, $auto, $raw) {
  if (-not $file) { return '' }
  $obj = [pscustomobject]@{
    at = (Get-Date).ToString('o')
    automatic_managed = $auto
    paging_files = @($raw)
    settings = @(Get-CurrentSettings)
  }
  $dir = Split-Path -Parent $file
  if ($dir -and -not (Test-Path -LiteralPath $dir)) {
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
  }
  $obj | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $file -Encoding UTF8
  return $file
}

function Restore-Backup($file) {
  if (-not $file -or -not (Test-Path -LiteralPath $file)) {
    throw "备份文件不存在：$file"
  }
  $b = Get-Content -LiteralPath $file -Raw -Encoding UTF8 | ConvertFrom-Json
  $raw = @($b.paging_files | Where-Object { $_ })
  if ($raw.Count -eq 0) {
    Remove-ItemProperty -Path $regPath -Name PagingFiles -ErrorAction SilentlyContinue
  } else {
    Set-ItemProperty -Path $regPath -Name PagingFiles -Value ([string[]]$raw) -Type MultiString
  }
  if ($null -ne $b.automatic_managed) {
    $cs = Get-CimInstance Win32_ComputerSystem
    Set-CimInstance -InputObject $cs -Property @{ AutomaticManagedPagefile = [bool]$b.automatic_managed }
  }
}

function Write-Result($obj) {
  $json = $obj | ConvertTo-Json -Depth 6 -Compress
  if ($ResultFile) {
    try {
      $dir = Split-Path -Parent $ResultFile
      if ($dir -and -not (Test-Path -LiteralPath $dir)) {
        New-Item -ItemType Directory -Force -Path $dir | Out-Null
      }
      Set-Content -LiteralPath $ResultFile -Value $json -Encoding UTF8
    } catch {}
  }
  $json
}

function New-Entry([string]$name, [int]$initial, [int]$max) {
  return [pscustomobject]@{
    path = $name; initial_mb = $initial; maximum_mb = $max;
    line = "$name $initial $max"
  }
}

function Get-DesiredEntries($existing, [string]$target, [string]$mode) {
  $t = $target.Trim()
  $targetMB = 20480
  if ($mode -ne 'replace_all') {
    foreach ($e in @($existing)) {
      if ("$($e.path)".Trim().ToLower() -eq $t.ToLower()) {
        $have = [math]::Max([int]$e.allocated_mb,
                            [math]::Max([int]$e.initial_mb, [int]$e.maximum_mb))
        if ($have -gt $targetMB) { $targetMB = $have }
      }
    }
  }
  $desired = @()
  foreach ($e in @($existing)) {
    $isTarget = ("$($e.path)".Trim().ToLower() -eq $t.ToLower())
    if ($isTarget) { continue }
    if ($mode -eq 'replace_all') { continue }
    if ($mode -eq 'remove_hdd') {
      # 只移除确认的机械盘或 USB；介质 Unknown、内置标记不明的条目
      # 一律保留，宁可少删也不误删 SSD 页面文件。
      $removable = ($e.media -eq 'HDD') -or ($e.bus -eq 'USB')
      if ($e.media -eq 'Unknown') { $removable = $false }
      if ($removable) { continue }
    }
    $desired += $e
  }
  $desired += (New-Entry $t $targetMB $targetMB)
  return @($desired)
}

function Test-DesiredMatch($expected, $actual) {
  if (@($expected).Count -ne @($actual).Count) { return $false }
  $exp = @{}
  foreach ($e in @($expected)) {
    $exp["$($e.path)".Trim().ToLower()] = "$($e.initial_mb) $($e.maximum_mb)"
  }
  foreach ($line in @($actual)) {
    $p = "$line".Trim() -split '\s+'
    if ($p.Count -lt 3) { return $false }
    $key = "$($p[0])".Trim().ToLower()
    if (-not $exp.ContainsKey($key)) { return $false }
    if ($exp[$key] -ne "$([int]$p[1]) $([int]$p[2])") { return $false }
  }
  return $true
}

if ($Action -eq 'rollback') {
  try {
    if (-not (Test-Admin)) { throw '回滚需要管理员权限' }
    Restore-Backup $BackupFile
    Write-Result ([pscustomobject]@{ ok = $true; action = 'rollback'; backup = $BackupFile })
  } catch {
    Write-Result ([pscustomobject]@{ ok = $false; action = 'rollback'; error = "$($_.Exception.Message)" })
  }
  exit 0
}

# inspect：枚举全部固定卷、实际页面文件用量和介质，只读。
if ($Action -eq 'inspect') {
try {
  $ramGb = [math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory / 1GB, 1)
  $auto = Get-AutoManaged
  $raw = Get-PagingRaw
  $current = Get-CurrentSettings
  $usage = Get-UsageList
  $drive = if ($env:SystemDrive) { $env:SystemDrive.Substring(0,1) } else { 'C' }
  $volumes = @(Get-AllVolumes)
  $volMap = @{}
  foreach ($v in $volumes) { $volMap[$v.drive] = $v }
  $entries = @(Get-PageEntries $raw $current $usage $volMap)
  $sys = $volMap["${drive}:"]
  $candidates = @($volumes | Where-Object { $_.eligible })
  $existing20 = $false
  $ssd20 = $false
  $ssdTotal = 0
  foreach ($e in $entries) {
    $isFixed20 = ([int]$e.initial_mb -eq 20480 -and [int]$e.maximum_mb -eq 20480)
    if ($isFixed20) { $existing20 = $true }
    if ($e.media -eq 'SSD') {
      $ssdTotal += [math]::Max([math]::Max([int]$e.allocated_mb, [int]$e.maximum_mb), [int]$e.initial_mb)
      if ($isFixed20) { $ssd20 = $true }
    }
  }
  Write-Result ([pscustomobject]@{
    ok = $true; action = 'inspect'; admin = (Test-Admin)
    ram_gb = $ramGb; eligible_ram = ($ramGb -le 16.5)
    automatic_managed = $auto; paging_files = @($raw)
    settings = @($current); usage = @($usage); entries = @($entries)
    existing_fixed_20gb = $existing20; ssd_fixed_20gb = $ssd20
    ssd_total_mb = $ssdTotal
    hdd_pagefiles = @($entries | Where-Object { $_.media -eq 'HDD' })
    unknown_pagefiles = @($entries | Where-Object { $_.media -notin @('SSD','HDD') })
    system_drive = "${drive}:"; system_disk = $sys
    volumes = @($volumes); candidates = @($candidates)
    selectable_volumes = @($volumes | Where-Object { $_.selectable })
  })
} catch {
  Write-Result ([pscustomobject]@{ ok = $false; action = 'inspect'; error = "$($_.Exception.Message)" })
}
exit 0
}

if ($Action -eq 'apply') {
  $before = $null
  try {
    if (-not $Target) { throw '没有指定页面文件路径' }
    $Target = [IO.Path]::GetFullPath($Target)
    $root = Split-Path -Parent $Target
    if (-not $root) { throw "页面文件路径不合法：$Target" }
    $volMap = Get-VolumeMap
    $letter = Get-DriveLetter $Target
    $d = $volMap[$letter]
    if (-not $d) { throw "目标盘不存在或不是固定卷：$letter" }

    $raw = Get-PagingRaw
    $current = Get-CurrentSettings
    $usage = Get-UsageList
    $entries = @(Get-PageEntries $raw $current $usage $volMap)
    $existingTarget = $entries | Where-Object {
      "$($_.name)".Trim().ToLower() -eq "$Target".Trim().ToLower() } | Select-Object -First 1
    $existingMB = 0
    if ($existingTarget) {
      $existingMB = [math]::Max([int]$existingTarget.allocated_mb,
                                [math]::Max([int]$existingTarget.initial_mb,
                                            [int]$existingTarget.maximum_mb))
    }
    $needMB = [math]::Max(0, 20480 - $existingMB)
    $why = @(Test-TargetDisk $d $needMB)
    if ($why.Count -gt 0) { throw ("目标盘不合格：" + ($why -join '；')) }
    $warnings = @()
    if ($d.media -ne 'SSD') {
      $warnings += "目标盘是 $($d.media)（不是 SSD）：速度较慢，可能更卡"
    }

    $auto = Get-AutoManaged
    $rawEntries = @()
    foreach ($line in @($raw)) {
      $p = "$line".Trim() -split '\s+'
      if ($p.Count -ge 1) {
        $eLetter = Get-DriveLetter $p[0]
        $ev = $volMap[$eLetter]
        $rawEntries += [pscustomobject]@{
          path = "$($p[0])"
          initial_mb = $(if ($p.Count -ge 2) { [int]$p[1] } else { 0 })
          maximum_mb = $(if ($p.Count -ge 3) { [int]$p[2] } else { 0 })
          media = $(if ($ev) { $ev.media } else { 'Unknown' })
          bus = $(if ($ev) { $ev.bus } else { '' })
          internal = $(if ($ev) { [bool]$ev.internal } else { $false })
        }
      }
    }
    if ($rawEntries.Count -eq 0) {
      foreach ($e in $entries) {
        $rawEntries += [pscustomobject]@{
          path = $e.name; initial_mb = [int]$e.initial_mb; maximum_mb = [int]$e.maximum_mb;
          media = $e.media; bus = $e.bus; internal = [bool]$e.internal
        }
      }
    }
    $desired = @(Get-DesiredEntries $rawEntries $Target $Mode)

    $before = [pscustomobject]@{
      automatic_managed = $auto
      paging_files = @($raw)
      settings = @($current)
      usage = @($usage)
    }

    if ($DryRun) {
      Write-Result ([pscustomobject]@{
        ok = $true; action = 'apply'; dry_run = $true; target = $Target;
        mode = $Mode; initial_mb = $InitialMB; maximum_mb = $MaxMB; disk = $d;
        warnings = @($warnings);
        before = $before; desired = @($desired); backup = ''
      })
      exit 0
    }

    if (-not (Test-Admin)) { throw '创建页面文件需要管理员权限（UAC 未通过）' }
    if ($BackupFile) { New-Backup $BackupFile $auto $raw | Out-Null }

    try {
      if ($auto -ne $false) {
        $cs = Get-CimInstance Win32_ComputerSystem
        Set-CimInstance -InputObject $cs -Property @{ AutomaticManagedPagefile = $false }
      }
      $desiredMap = @{}
      foreach ($e in $desired) { $desiredMap["$($e.path)".Trim().ToLower()] = $e }

      # 删除不在目标集合里的 WMI 条目；已有条目只更新大小。
      foreach ($s in @(Get-CimInstance Win32_PageFileSetting -ErrorAction SilentlyContinue)) {
        $key = "$($s.Name)".Trim().ToLower()
        if (-not $desiredMap.ContainsKey($key)) {
          Remove-CimInstance -InputObject $s -ErrorAction SilentlyContinue
        } else {
          $want = $desiredMap[$key]
          if ([int]$s.InitialSize -ne [int]$want.initial_mb -or
              [int]$s.MaximumSize -ne [int]$want.maximum_mb) {
            Set-CimInstance -InputObject $s -Property @{
              InitialSize = [int]$want.initial_mb; MaximumSize = [int]$want.maximum_mb
            } -ErrorAction SilentlyContinue
          }
        }
      }
      foreach ($e in $desired) {
        try {
          New-CimInstance -ClassName Win32_PageFileSetting -Property @{
            Name = $e.path; InitialSize = [int]$e.initial_mb; MaximumSize = [int]$e.maximum_mb
          } -ErrorAction SilentlyContinue | Out-Null
        } catch {}
      }

      $lines = @($desired | ForEach-Object { "$($_.path) $([int]$_.initial_mb) $([int]$_.maximum_mb)" })
      Set-ItemProperty -Path $regPath -Name PagingFiles -Value ([string[]]$lines) -Type MultiString

      $afterRaw = @(Get-PagingRaw)
      if (-not (Test-DesiredMatch $desired $afterRaw)) {
        throw "写入后回读不一致：期望=$($lines -join ' | ')；实际=$($afterRaw -join ' | ')"
      }
      $afterSet = @(Get-CurrentSettings)
      Write-Result ([pscustomobject]@{
        ok = $true; action = 'apply'; mode = $Mode; target = $Target;
        initial_mb = $InitialMB; maximum_mb = $MaxMB; disk = $d;
        warnings = @($warnings);
        before = $before; desired = @($desired); after_paging_files = @($afterRaw);
        after_settings = @($afterSet); backup = $BackupFile; reboot_required = $true
      })
    } catch {
      $msg = "$($_.Exception.Message)"
      try {
        if ($BackupFile -and (Test-Path -LiteralPath $BackupFile)) {
          Restore-Backup $BackupFile
          $msg += '；已按备份回滚'
        }
      } catch {
        $msg += '；回滚也失败：' + "$($_.Exception.Message)"
      }
      Write-Result ([pscustomobject]@{ ok = $false; action = 'apply'; error = $msg; backup = $BackupFile })
    }
  } catch {
    Write-Result ([pscustomobject]@{ ok = $false; action = 'apply'; error = "$($_.Exception.Message)" })
  }
  exit 0
}
