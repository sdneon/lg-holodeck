# Read-only listing of the Looking Glass Go's own storage (MTP) for Holodeck's "On the Go" view.
# Copies only the small playlist files to -Work (a temp folder) and writes -Out (JSON). Nothing on the Go is changed.
param([Parameter(Mandatory)][string]$Work, [Parameter(Mandatory)][string]$Out, [string]$Device = 'Looking Glass Go')
$ErrorActionPreference = 'Stop'
$enc = New-Object System.Text.UTF8Encoding($false)
function Save-Result($obj) { [IO.File]::WriteAllText($Out, ($obj | ConvertTo-Json -Depth 6 -Compress), $enc) }

$sh = New-Object -ComObject Shell.Application
$dev = $sh.NameSpace(17).Items() | Where-Object { $_.Name -eq $Device } | Select-Object -First 1
if (-not $dev) { Save-Result @{ found = $false; error = 'The Go is not listed under This PC (plug it in and switch it on).' }; exit 0 }
$storage = $dev.GetFolder.Items() | Select-Object -First 1
if (-not $storage) { Save-Result @{ found = $false; error = 'The Go shows no storage (unlock it, or replug).' }; exit 0 }
$root = $storage.GetFolder

$want = @()                                  # (local file, item) pairs to copy
function Add-Copy($item, $sub) {
    $dir = if ($sub) { Join-Path $Work $sub } else { $Work }
    $dir = (New-Item -ItemType Directory -Force $dir).FullName
    $script:want += , @((Join-Path $dir $item.Name), $item, $dir)
}

$top = @()
$folders = @()
foreach ($it in $root.Items()) {
    if ($it.IsFolder) {
        if ($it.Name -eq 'Content') {
            foreach ($c in $it.GetFolder.Items()) {
                if ($c.IsFolder) {
                    $files = @($c.GetFolder.Items() | Where-Object { -not $_.IsFolder })
                    $media = @($files | Where-Object { $_.Name -match '\.(jpe?g|png|mp4|webp)$' })
                    $folders += @{ name = $c.Name; files = $files.Count; media = $media.Count }
                    foreach ($f in $files) {
                        if ($f.Name -in 'playlist.m3u', 'playlist_state.json') { Add-Copy $f ('Content\' + $c.Name) }
                    }
                } elseif ($c.Name -eq 'SyncPlaylistDatabase.json') { Add-Copy $c 'Content' }
            }
        }
    } else {
        $top += $it.Name
        if ($it.Name -eq 'currentlyPlaying.json' -or $it.Name -match '\.m3u$') { Add-Copy $it '' }
    }
}

foreach ($w in $want) { $sh.NameSpace($w[2]).CopyHere($w[1], 0x614) }   # no UI, yes to all, no errors shown
$deadline = (Get-Date).AddSeconds(30)                                    # CopyHere is asynchronous
while ((Get-Date) -lt $deadline -and @($want | Where-Object { -not (Test-Path -LiteralPath $_[0]) }).Count) { Start-Sleep -Milliseconds 300 }
Start-Sleep -Milliseconds 500

$texts = @{}
foreach ($w in $want) {
    $rel = $w[0].Substring($Work.TrimEnd('\').Length + 1)
    if (Test-Path -LiteralPath $w[0]) { $texts[$rel] = [IO.File]::ReadAllText($w[0], $enc) } else { $texts[$rel] = $null }
}
Save-Result @{ found = $true; device = $Device; top = $top; folders = $folders; texts = $texts }
