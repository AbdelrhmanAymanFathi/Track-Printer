# Track Printer — Windows Server handoff

This README is the project handoff for the next person or coding assistant working on Track Printer. Read it before changing code or configuring the server.

## Project goal

Use **Windows Server as the only print server** for the HP Color LaserJet MFP M680. Windows Server shares one printer queue with the Windows client PCs, sends jobs to the physical printer, and archives the completed print stream for the Track Printer dashboard.

There is no Linux/CUPS print gateway in this design.

## Required network topology

The physical HP printer is connected by Ethernet to the router, and the Windows Server is also connected by Ethernet to that same router. Both must be reachable on the same local network (preferably the same subnet/VLAN). The router is only providing LAN connectivity; Windows Server is the print server.

```text
Windows clients ──LAN──┐
                       ├── Router / LAN switch
Windows Server ──LAN───┤
HP printer ──────LAN───┘
```

Give the printer and Windows Server stable addresses (DHCP reservations are recommended). The server must be able to reach the printer on TCP port 9100, and clients must be able to reach the server's shared printer. If the router has guest Wi-Fi isolation, VLAN separation, or client isolation enabled, allow the required traffic between these devices or place them on the same trusted LAN. Do not configure internet port forwarding for the printer or dashboard.

Before creating the queue, verify from Windows Server:

```powershell
Test-NetConnection -ComputerName "<PRINTER-IP>" -Port 9100
```

The result should show `TcpTestSucceeded : True`. Replace `<PRINTER-IP>` with the printer's current LAN address when running the setup script.

## What is implemented

1. **Print sharing:** `setup_windows_server.ps1` installs the Windows Print Server role, creates a TCP/IP queue to the printer on RAW port 9100, shares it as `Delton-M680`, enables “keep printed jobs,” and enables applicable Windows printer-sharing firewall rules.
2. **Spool capture:** `watch_windows_spool.ps1` runs as a startup scheduled task under SYSTEM. It polls the Windows queue, waits until a job is printed and its `.SPL` file is stable, then POSTs that file and the available job metadata to the local dashboard. A local state file prevents the same retained job from being captured repeatedly.
3. **Dashboard:** `app.py` provides the Arabic web UI, search, categories, CSV export, file archive, and download/view links. It can also poll the HP printer’s Color Usage Job Log when `LOG_URL` and the printer administrator password are supplied.
4. **Branding:** `assets/delton-logo.png` is served locally and copied to the Windows installation by the setup script.
5. **Windows launch:** `start_windows_server.ps1` starts the dashboard and prompts interactively for the optional HP job-log URL and password.

## Important capture limitation

The archive contains the **rendered Windows print spool stream** (`.SPL`) sent to the printer. It is not guaranteed to be the original Word, Excel, or PDF file. Depending on the installed driver and print settings, the stream may be PCL, PostScript, EMF, or another format. The app can preview PDF, PCL, or PostScript when the relevant converter is installed; other streams can still be downloaded.

The account and document title come from the Windows print queue. Windows may report the print server rather than the originating client computer, depending on the driver and queue metadata.

## Files and responsibilities

| File | Purpose |
|---|---|
| `app.py` | Dashboard, HP job-log polling, local HTTP endpoints, and print-file archive |
| `setup_windows_server.ps1` | Administrator setup for the print queue, sharing, firewall, app files, and capture task |
| `watch_windows_spool.ps1` | Polls retained Windows spool jobs and sends completed `.SPL` files to the app |
| `start_windows_server.ps1` | Starts the dashboard interactively; keeps any printer password in process memory |
| `assets/delton-logo.png` | Company logo shown in the dashboard |
| `tests/test_capture_endpoint.py` | Tests capture metadata, full account name, logo serving, and file download |

The repository intentionally does **not** contain the live database, printer certificate, captured documents, imported printer pages, or local classification word lists. These files are ignored by Git.

## Windows Server prerequisites

- A supported Windows Server installation on the same LAN as the printer and client computers.
- A stable/reserved IP address for the server and printer; both are wired to the same router/LAN as described above.
- Network access from the server to the printer’s TCP port 9100.
- Python 3 installed so `py.exe` or `python.exe` is available to the administrator who starts the dashboard.
- A signed HP printer driver installed on the server. The script’s default driver name is `HP Universal Printing PCL 6`; the exact name must match `Get-PrinterDriver`. The script can also install a driver INF when `-DriverInf` is provided.
- Administrator rights to install the Print Server role, create a shared queue, configure the firewall, and register a scheduled task.

## Windows Server setup — step by step

### 1. Get the project onto the server

Clone/download this repository on the Windows Server. Do not copy `jobs.db`, `printer.pem`, `last_page.html`, local word lists, or captured print files from another machine.

### 2. Install the HP driver

Install the signed HP driver package on Windows Server before creating the queue. Check its exact registered name:

```powershell
Get-PrinterDriver | Select-Object -ExpandProperty Name
```

If installing from an INF, use the INF file path (not just its folder) in the setup command below.

### 3. Create and share the queue

Open **Windows PowerShell as Administrator** in the project directory. Replace the example address with the printer’s actual IP, and replace the driver name if Windows registered it differently:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\setup_windows_server.ps1 `
  -PrinterAddress "192.0.2.10" `
  -PrinterName "Delton-M680" `
  -ShareName "Delton-M680" `
  -DriverName "HP Universal Printing PCL 6"
```

To supply the driver INF:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\setup_windows_server.ps1 `
  -PrinterAddress "192.0.2.10" `
  -DriverName "EXACT DRIVER NAME FROM Get-PrinterDriver" `
  -DriverInf "C:\Drivers\HP\printer-driver.inf"
```

The script installs the Print Server feature, creates/updates the queue and share, sets `KeepPrintedJobs`, copies the app to `%ProgramData%\TrackPrinter`, enables the PrintService operational log, and registers/starts the `TrackPrinter-Spool-Capture` scheduled task.

### 4. Start the dashboard

Run this in PowerShell on the server:

```powershell
& "$env:ProgramData\TrackPrinter\start_windows_server.ps1"
```

- Enter the full HP Color Usage Job Log URL if you want the dashboard’s printer-report job table and usage totals.
- Entering the URL prompts for the printer administrator password using a secure prompt. The password is not written to the repository or a config file; it remains in the running app process environment.
- Press **Enter** at the URL prompt to skip HP report polling. Spool file capture can still work, but the printer-report job table and totals will not be populated from HP.
- Keep the dashboard process running. The spool watcher is an automatic startup task, but the dashboard itself is started manually by this script.

Open the dashboard locally on the server:

```text
http://127.0.0.1:8080
```

The dashboard intentionally binds to loopback and has no login system. Do not expose port 8080 to the LAN or the internet.

### 5. Add the shared printer to Windows clients

On each client, add the shared printer once:

1. Open **Settings → Bluetooth & devices → Printers & scanners → Add device → Add manually**.
2. Choose **Select a shared printer by name**.
3. Enter `\\SERVER-NAME\Delton-M680` (or `\\SERVER-IP\Delton-M680`).
4. Use the signed driver supplied by the print server and print a test page.

Do not use `Win + R` as the printer-install workflow; use the Add Printer wizard. If clients are joined to Active Directory, prefer the server’s domain DNS name. Point and Print policies may require administrator approval to install the server’s driver.

## Verify the installation

Run these commands on Windows Server:

```powershell
Get-Printer -Name "Delton-M680" |
  Format-List Name,DriverName,PortName,Shared,ShareName,KeepPrintedJobs

Get-ScheduledTask -TaskName "TrackPrinter-Spool-Capture"
Get-ScheduledTaskInfo -TaskName "TrackPrinter-Spool-Capture"
Get-PrintJob -PrinterName "Delton-M680"
```

Then print a small test document from a client and verify:

1. It prints successfully through the Windows Server share.
2. The dashboard process is still running.
3. A captured file appears under **ملفات الطباعة المحفوظة**.
4. A `.SPL` download contains the captured spool bytes. Preview availability depends on the stream format.

Capture watcher logs and deduplication state are stored in `%ProgramData%\TrackPrinter\spool-capture.log` and `%ProgramData%\TrackPrinter\captured-jobs.json`. The watcher retries uploads while the retained spool file is available if the dashboard was not running yet.

## Troubleshooting

- **Queue creation says the driver is missing:** install the signed HP driver, copy the exact name from `Get-PrinterDriver`, and rerun setup with `-DriverName`. If needed, pass its INF path with `-DriverInf`.
- **Client cannot find/connect to the share:** confirm the client can resolve/reach the server, use `\\SERVER-NAME\Delton-M680` in the Add Printer wizard, and check Windows Firewall/domain Point and Print policy.
- **Job prints but no archive file appears:** confirm `KeepPrintedJobs` is `True`, the scheduled task is running, and the dashboard is running at `127.0.0.1:8080`. Inspect `spool-capture.log` and the queue’s retained jobs.
- **File archive appears but HP job totals are empty:** enter the HP Color Usage Job Log URL when starting the dashboard. The spool watcher and HP report polling are separate data sources.
- **The file cannot preview:** download the `.SPL` file. It may be a Windows/driver-specific stream rather than PDF/PCL/PostScript.

## Development and validation

The Python app uses only the standard library. From a development machine with Python 3:

```bash
python -m unittest discover -s tests -v
python -m py_compile app.py tests/test_capture_endpoint.py
```

PowerShell scripts must be validated on the target Windows Server; a Linux development environment cannot execute the Windows PrintManagement cmdlets or confirm the server’s driver behavior.

## Handoff instructions for Claude

Treat this README as the project requirements and deployment plan. The target is Windows Server only; do not reintroduce Linux/CUPS. Guide the user one step at a time, ask for command output before proceeding when setup fails, never request or repeat passwords, and do not claim that `.SPL` is the original source document. The immediate deployment parameters to confirm are the server name/IP, the printer IP, the exact installed HP driver name, and whether HP job-log polling is required.
