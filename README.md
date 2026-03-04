# CLIMERS Data Source Uptime Monitor

Monitors the availability of remote climate-data endpoints used in the CLIMERS
course assignments and provides a live dashboard to visualise uptime history.

If any data source goes down before or during class, you will know immediately
instead of having students hit cryptic download errors.

## Monitored sources

| Source | URL | Notes |
|--------|-----|-------|
| GISTEMP CSV | `https://data.giss.nasa.gov/gistemp/tabledata_v4/ZonAnn.Ts+dSST.csv` | NASA zonal temperature anomalies |
| SOI text | `https://www.bom.gov.au/clim_data/IDCKGSH000/soi_monthly.txt` | Australian BOM Southern Oscillation Index |
| OPeNDAP SST | `https://psl.noaa.gov/thredds/dodsC/Datasets/noaa.ersst.v5/sst.mnmean.nc` | NOAA ERSSTv5 via OPeNDAP (checks `.das` metadata) |

## Prerequisites

You need **Python 3.11+** and [**uv**](https://docs.astral.sh/uv/) (the fast
Python package manager).

### Installing uv

#### macOS

```bash
# Homebrew (recommended)
brew install uv

# or standalone installer
curl -LsSf https://astral.sh/uv/install.sh | sh
```

#### Linux

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

After installing, restart your shell or run `source ~/.bashrc` /
`source ~/.zshrc` so that `uv` is on your `PATH`.

#### Windows

```powershell
# PowerShell (run as your normal user, not Admin)
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

After installing, restart your terminal so that `uv` is on your `PATH`.

> **Tip:** On all platforms you can verify the installation with `uv --version`.

## Installation

1. **Clone the repository:**

   ```bash
   git clone https://github.com/nfb2021/marimo_uptime_monitor.git
   cd marimo_uptime_monitor
   ```

3. **Install dependencies** (uv creates an isolated virtual environment
   automatically):

   macOS / Linux:

   ```bash
   uv sync
   ```

   Windows (PowerShell):

   ```powershell
   uv sync
   ```

   That's it -- no need to manually create a venv or run `pip install`.

## Usage

### Run a single check

```bash
uv run python monitor_sources.py --once
```

Example output:

```
[2026-03-04 10:16:44 UTC]  Availability check
  OK    200    423ms  GISTEMP CSV
  OK    200     56ms  SOI text
  OK    200    748ms  OPeNDAP SST
```

This creates (or appends to) the database at `data/source_availability.duckdb`.

### Run continuous monitoring

```bash
uv run python monitor_sources.py
```

By default it checks every **60 minutes**. Customise with `--interval`:

```bash
# Check every 30 minutes
uv run python monitor_sources.py --interval 1800
```

Stop with `Ctrl+C`.

### Open the dashboard

```bash
uv run marimo run source_dashboard.py
```

This opens a browser at `http://localhost:2718` with:

- **Status cards** -- current state of each source (last check)
- **Availability timeline** -- green/red scatter over time per source
- **Response-time chart** -- latency trends per source
- **Summary statistics** -- total / successful / failed checks

#### Zero-install alternative with uvx

If you don't want to clone the repo and install dependencies, you can run the
dashboard directly (provided you have `uv` installed and a copy of
`source_dashboard.py`):

```bash
uvx marimo run source_dashboard.py
```

The inline script metadata at the top of the file tells `uvx` which
dependencies to fetch.

### CLI reference

```
usage: monitor_sources.py [-h] [--interval SECONDS] [--db PATH] [--once]

options:
  --interval SECONDS  Seconds between checks (default: 3600)
  --db PATH           Path to the DuckDB database file
                      (default: data/source_availability.duckdb)
  --once              Run a single check and exit
```

## Project structure

```
marimo_uptime_monitor/
├── monitor_sources.py            # Availability checker (CLI)
├── source_dashboard.py           # Marimo live dashboard
├── climers-dashboard.service     # systemd user service for Linux deployment
├── pyproject.toml                # Project metadata & dependencies
├── uv.lock                       # Locked dependency versions
└── data/
    └── source_availability.duckdb  # Created on first run (git-ignored)
```

## Database schema

The DuckDB database contains a single table:

```sql
CREATE TABLE checks (
    timestamp        TIMESTAMPTZ,
    source           TEXT,        -- e.g. 'GISTEMP CSV'
    url              TEXT,
    reachable        BOOLEAN,
    status_code      INTEGER,     -- NULL on connection error / timeout
    response_time_ms DOUBLE,
    error            TEXT         -- NULL when reachable
);
```

You can query it directly:

```bash
uv run python -c "
import duckdb
con = duckdb.connect('data/source_availability.duckdb', read_only=True)
print(con.execute('SELECT * FROM checks ORDER BY timestamp DESC LIMIT 10').fetchdf())
con.close()
"
```

## Deploying as a systemd service (Linux)

For long-running monitoring (e.g. 3 weeks), use the included systemd user service
to keep the dashboard alive across reboots and crashes.

### Setup

1. **Copy the project** to your home directory on the Linux machine:

   ```bash
   # adjust the source path as needed
   cp -r marimo_uptime_monitor ~/marimo_uptime_monitor
   cd ~/marimo_uptime_monitor
   uv sync
   ```

2. **Install the service file:**

   ```bash
   mkdir -p ~/.config/systemd/user
   cp climers-dashboard.service ~/.config/systemd/user/
   systemctl --user daemon-reload
   ```

3. **Enable and start the service:**

   ```bash
   systemctl --user enable climers-dashboard
   systemctl --user start climers-dashboard
   ```

4. **Enable lingering** so the service runs even when you're not logged in:

   ```bash
   sudo loginctl enable-linger $USER
   ```

### Checking status and logs

```bash
# Service status
systemctl --user status climers-dashboard

# Follow live logs
journalctl --user -u climers-dashboard -f

# Logs since last boot
journalctl --user -u climers-dashboard -b
```

### Accessing the dashboard

Visit `http://<host>:2718` in your browser.

If the machine has a firewall, open port 2718:

```bash
# UFW
sudo ufw allow 2718/tcp

# firewalld
sudo firewall-cmd --add-port=2718/tcp --permanent && sudo firewall-cmd --reload
```

### Stopping after 3 weeks

```bash
systemctl --user stop climers-dashboard
systemctl --user disable climers-dashboard
```

### Customising the service

The service file assumes:
- The project lives at `~/marimo_uptime_monitor`
- `uv` is installed at `~/.local/bin/uv`

Edit `~/.config/systemd/user/climers-dashboard.service` and run
`systemctl --user daemon-reload` if you need to adjust paths.

## Troubleshooting

| Problem | Solution |
|---------|----------|
| `uv: command not found` | Re-open your terminal after installing uv, or add its bin directory to your PATH |
| `No database found` in the dashboard | Run `uv run python monitor_sources.py --once` first |
| SOI text shows `HTTP 403` | BOM occasionally blocks automated requests; this is expected and will resolve on retry |
| GISTEMP times out | NASA servers can be slow; the 10 s timeout is intentional to avoid hanging |
| Windows: `python` not found | Use `uv run python` (uv manages the Python installation for you) |
