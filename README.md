# Track Printer

Local print-job dashboard and archive for an HP Color LaserJet MFP M680. Windows Server shares the queue and a companion PowerShell watcher archives each completed spool file to the dashboard. No Linux print gateway is used.

## What is archived

Windows stores the rendered print stream (`.SPL`) in its spool directory. The watcher copies that stream after the job is printed and records the spooler's document title, account, and timestamp. This is the data sent to the printer, not necessarily the original Word/PDF file. Some drivers produce a stream that the dashboard cannot preview; it remains available to download as `.SPL`.

The spooler must keep printed jobs enabled so the watcher has time to collect the file. Configure backups and access controls for the archive because print jobs may contain confidential information.

## Windows Server setup

1. Use a supported Windows Server installation on the same LAN as the printer and client PCs. Reserve a stable IP for the server.
2. Install the signed HP driver on the server. The default driver name expected by the script is `HP Universal Printing PCL 6`; use the exact installed driver name if it differs.
3. Copy or clone this project to the server. Open **Windows PowerShell as Administrator** in the project directory.
4. Run:

   ```powershell
   .\setup_windows_server.ps1 -PrinterAddress "192.0.2.10" -DriverName "HP Universal Printing PCL 6"
   ```

   Replace the example IP with the printer's actual IP. If the driver INF is not already installed, pass its path with `-DriverInf "C:\Drivers\HP\hpcm....inf"` and still provide the exact `-DriverName`.
5. On the server, start the dashboard:

   ```powershell
   & "$env:ProgramData\TrackPrinter\start_windows_server.ps1"
   ```

   Enter the HP job-log URL and printer administrator password when prompted. Leave the URL blank to use the captured spool archive without polling the printer's job report. The password is only held in the app process environment while it runs.
6. Open the dashboard on the server at `http://127.0.0.1:8080`.
7. On each Windows client, add the shared printer once using `\\SERVER-NAME\Delton-M680` (or `\\SERVER-IP\Delton-M680`). Use the server's signed printer driver.

The setup script installs the Print Server role, creates a TCP/IP printer queue to the HP on RAW port 9100, shares it, enables retained print jobs, and starts the spool watcher at system startup. Keep the dashboard process running for captures to be archived.

## Data and configuration

The app uses only the Python standard library. The Delton logo is served locally from `assets/delton-logo.png`. On Windows Server, database, certificate, spool archive, and classification files are kept under `%ProgramData%\TrackPrinter`. Local data and printer credentials are excluded from Git.

The HP job-log page URL is intentionally not hard-coded. `start_windows_server.ps1` prompts for it; the environment variable `LOG_URL` can also be set for manual launches. The app binds to loopback only; do not expose its unauthenticated dashboard directly to the LAN.

## Limits

- Captured files are Windows spool streams, not guaranteed original documents.
- Preview is supported for PDF, PCL, and PostScript when their converters are installed. Other spool formats can still be downloaded.
- Client computer identity may be reported as the print server depending on Windows driver and queue metadata. The account/document information comes from the Windows print queue.
