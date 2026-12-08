"""
Lothian Birds report generotor
-----------------
Generates a formatted HTML report and writes it to index.html.
Intended to be run on a schedule via GitHub Actions.
"""

# ── Standard library imports ───────────────────────────────────────────────
from logging import config
import os
import pandas as pd
import re
import requests
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

# ── Local imports ──────────────────────────────────────────────────────────
from html_generator import build_html

# ── Constants ─────────────────────────────────────────────────────────────
OUTPUT_FILE_ALL = "docs/birds_all.html"
OUTPUT_FILE_ALL_DATE = "docs/birds_all_date.html"
OUTPUT_FILE_NOTABLE = "docs/index.html"
OUTPUT_FILE_NOTABLE_DATE = "docs/obs_date.html"
OBS_CACHE_FILE = "docs/obs_cache.csv"
DAILY_COUNT_FILE = "docs/daily_obs_counts.csv"
MONTHLY_COUNT_FILE = "docs/monthly_obs_counts.csv"
MONTHLY_CHART = "docs/monthly_chart.png"
TIMEZONE = "Europe/London"
EBIRD_API_KEY_NAME = "EBIRD_API_KEY"
EBIRD_API_KEY = os.environ.get(EBIRD_API_KEY_NAME)
HEADERS = {'X-eBirdApiToken': EBIRD_API_KEY}
SPECIES_CONFIG_YAML_FILE_NAME = "species_config.yml"
TAXON_FILE_NAME = "ebird_taxon.csv"
REGION_CONFIG_YAML_FILE_NAME = "regions_config.yml"

# ── Functions ─────────────────────────────────────────────────────────────

def get_timestamp() -> str:
    """Return the current local time as a formatted string."""
    return datetime.now(ZoneInfo(TIMEZONE)).strftime("%d/%m/%Y %H:%M")


def get_last_n_days(n=6):
    """Generate list of dates for the last n days (including today) to use in API query"""
    today = datetime.now()
    dates = []
    for i in range(n):
        date = today - timedelta(days=i)
        dates.append(date.strftime("%Y/%m/%d"))
    return dates


def _read_timestamp_from_html(html_file: str) -> datetime | None:
    """Extract the 'Last updated' timestamp from a previously generated report.
    Used to figure out of cache should be cleared."""
    path = Path(html_file)
    if not path.exists():
        return None
    
    content = path.read_text(encoding="utf-8")
    match = re.search(r"Last updated: <strong>(.*?)</strong>", content)
    if not match:
        return None
    
    timestamp_str = match.group(1).strip()
    try:
        return datetime.strptime(timestamp_str, "%d/%m/%Y %H:%M")
    except ValueError:
        return None


def load_cached_obs(cache_file: str) -> pd.DataFrame:
    """Load cached observations, or return empty DataFrame if cache is stale or missing."""
    path = Path(cache_file)
    if not path.exists():
        return pd.DataFrame()

    last_updated = _read_timestamp_from_html(OUTPUT_FILE_NOTABLE)
    if last_updated is None:
        return pd.DataFrame()

    today = datetime.now(ZoneInfo(TIMEZONE)).date()
    if last_updated.date() != today:
        print("  Cache is from previous day, starting fresh.")
        return pd.DataFrame()

    try:
        return pd.read_csv(path)
    except pd.errors.EmptyDataError:
        print("  Cache file is empty, starting fresh.")
        return pd.DataFrame()


def save_cached_obs(obs: pd.DataFrame, cache_file: str) -> None:
    """Persist observations to disk for reuse on next run."""
    Path(cache_file).parent.mkdir(parents=True, exist_ok=True)
    obs.to_csv(cache_file, index=False)


def filter_excluded_obs(obs: pd.DataFrame, bird_config: dict) -> pd.DataFrame:
    """
    Remove observations based on exclusion rules in species config:
    - Remove all records from fully excluded users
    - Remove specific species records from partially excluded users
    """
    exclusions = bird_config.get('settings', {}).get('exclusions', {})
    if not exclusions:
        return obs

    # Exclude all records from blocked users
    blocked_users = exclusions.get('users') or []
    if blocked_users:
        obs = obs[~obs['userDisplayName'].isin(blocked_users)]

    # Exclude specific species from specific users
    user_species = exclusions.get('user_species') or {}
    for user, species_list in user_species.items():
        mask = (obs['userDisplayName'] == user) & (obs['comName'].isin(species_list))
        obs = obs[~mask]

    return obs


def generate_monthly_chart(monthly_file: str, chart_file: str) -> None:
    """
    TODO - not used yet
    Generate a bar chart of monthly eBird observation counts for the current
    year and three previous years, and save it as a PNG.
    """
    import matplotlib.pyplot as plt
    import numpy as np

    monthly_df = load_monthly_counts(monthly_file)
    if monthly_df.empty:
        print("  Monthly counts file not found or empty, skipping chart.")
        return

    months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
              'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

    # Reindex to ensure correct month order, fill missing with 0
    monthly_df = monthly_df.reindex(months).fillna(0)

    # Take only the 4 most recent years that have any data
    current_year = str(datetime.now(ZoneInfo(TIMEZONE)).year)
    all_years = [col for col in monthly_df.columns if col.isdigit()]
    all_years_with_data = [y for y in all_years if monthly_df[y].astype(int).sum() > 0]
    years_to_plot = sorted(all_years_with_data)[-4:]

    if not years_to_plot:
        print("  No year data to plot in monthly counts.")
        return

    # Your original colour scheme: greyscale progression, light red for latest year
    colors = ['#e0dcdc', '#cbbaba', '#a89a9a', '#FF9999']
    # If fewer than 4 years, take the last n colors so latest year is always red
    colors = colors[-len(years_to_plot):]

    x = np.arange(len(months))
    n = len(years_to_plot)
    bar_width = 0.2
    offsets = np.linspace(-(n - 1) / 2, (n - 1) / 2, n) * bar_width

    fig, ax = plt.subplots(figsize=(8, 5))
    fig.patch.set_facecolor('white')
    ax.spines['top'].set_visible(False)
    ax.spines['right'].set_visible(False)

    for year, color, offset in zip(years_to_plot, colors, offsets):
        values = monthly_df[year].astype(int).tolist()
        ax.bar(x + offset, values, bar_width, label=year, color=color)

    # Y-axis upper bound: ignore placeholder zeros for future months in current year
    current_year_nonzero = monthly_df[current_year][monthly_df[current_year].astype(int) > 1]
    comparison_vals = [monthly_df[y].astype(int).max() for y in years_to_plot if y != current_year]
    if not current_year_nonzero.empty:
        comparison_vals.append(current_year_nonzero.astype(int).max())
    max_value = max(comparison_vals) if comparison_vals else 10000

    year_range = f"{years_to_plot[0]}–{years_to_plot[-1]}"
    ax.set_title(f'Clyde Monthly eBird Records ({year_range})', fontsize=14, pad=10)
    ax.set_xticks(x)
    ax.set_xticklabels(months, fontsize=10)
    ax.tick_params(axis='y', labelsize=10)
    ax.legend(fontsize=10)
    ax.grid(True, alpha=0.3, axis='y')
    ax.set_ylim(0, max_value * 1.05)
    ax.set_yticks(range(0, int(max_value * 1.05) + 1000, 2500))

    plt.tight_layout()
    Path(chart_file).parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(chart_file, dpi=150, bbox_inches='tight')
    plt.close(fig)
    print(f"  Monthly chart saved: {chart_file}")


def load_daily_counts(count_file: str) -> pd.DataFrame:
    """Load historical daily observation counts from CSV, or return empty DataFrame."""
    path = Path(count_file)
    if not path.exists():
        return pd.DataFrame(columns=["date", "obs_count"])
    try:
        df = pd.read_csv(path, parse_dates=["date"])
        df["date"] = df["date"].dt.date
        return df
    except (pd.errors.EmptyDataError, KeyError):
        return pd.DataFrame(columns=["date", "obs_count"])


def load_monthly_counts(monthly_file: str) -> pd.DataFrame:
    """Load the monthly obs counts CSV, or return empty DataFrame if missing."""
    path = Path(monthly_file)
    if not path.exists():
        return pd.DataFrame()
    try:
        return pd.read_csv(monthly_file, index_col="Month")
    except (pd.errors.EmptyDataError, ValueError):
        return pd.DataFrame()


def update_daily_counts(obs: pd.DataFrame, count_file: str) -> None:
    if obs.empty:
        return

    obs_copy = obs.copy()
    obs_copy["obs_date"] = pd.to_datetime(obs_copy["obsDt"]).dt.date
    fresh_counts = (
        obs_copy
        .groupby("obs_date")
        .size()
        .reset_index(name="obs_count")
        .rename(columns={"obs_date": "date"})
    )

    history = load_daily_counts(count_file)

    updated = (
        pd.concat([history, fresh_counts], ignore_index=True)
        .groupby("date", as_index=False)["obs_count"]
        .max()                          # keep higher value for duplicate dates
        .sort_values("date")
        .reset_index(drop=True)
    )

    Path(count_file).parent.mkdir(parents=True, exist_ok=True)
    updated.to_csv(count_file, index=False)

    refreshed = fresh_counts["date"].isin(history["date"]).sum()
    added = len(fresh_counts) - refreshed

    update_monthly_counts(updated, MONTHLY_COUNT_FILE)


def update_monthly_counts(daily_counts: pd.DataFrame, monthly_file: str) -> None:
    """
    Aggregate the full daily counts history by month/year and update the
    monthly counts CSV — only writing a value if it exceeds what's already stored.
    """
    if daily_counts.empty:
        return

    monthly_df = load_monthly_counts(monthly_file)
    if monthly_df.empty:
        months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
        monthly_df = pd.DataFrame(index=months)
        monthly_df.index.name = "Month"

    daily = daily_counts.copy()
    daily["date"] = pd.to_datetime(daily["date"])
    daily["month_abbr"] = daily["date"].dt.strftime("%b")
    daily["year"] = daily["date"].dt.strftime("%Y")

    fresh_monthly = (
        daily
        .groupby(["month_abbr", "year"])["obs_count"]
        .sum()
        .reset_index()
    )

    updated_cells = 0
    for _, row in fresh_monthly.iterrows():
        month = row["month_abbr"]
        year = row["year"]
        count = row["obs_count"]

        if month not in monthly_df.index:
            print(f"  Skipping {month} — not found in monthly counts index.")
            continue
        if year not in monthly_df.columns:
            monthly_df[year] = 0

        current_val = int(monthly_df.at[month, year]) if pd.notna(monthly_df.at[month, year]) else 0
        if count > current_val:
            monthly_df.at[month, year] = count
            updated_cells += 1

    monthly_df.to_csv(monthly_file, index=True)
    print(f"  Monthly counts updated: {updated_cells} cell(s) refreshed.")

def get_recent_checklists(ebird_regions: list[str], report_duration: int): 
    """ Query eBird API to get list of recent checklists """
    dates = get_last_n_days(report_duration + 1) 
    checklist_list = []
    for region in ebird_regions:
        for date in dates:
            time.sleep(2) # introduce wait because of frequent 'too many requests' errors
            url = f'https://api.ebird.org/v2/product/lists/{region}/{date}?maxResults=200'
            try:
                response = requests.get(url, headers=HEADERS)
                response.raise_for_status()  # Will raise an HTTPError for bad responses
                checklists = response.json()
            except (requests.RequestException, ValueError) as e:
                print(f"Error fetching data for {region} on {date}: {e}")
                continue
            df = pd.DataFrame.from_records(checklists) 
            checklist_list.append(df)

    if not checklist_list:
        return []
        
    # Combine all checklists to one data frame
    df = pd.concat(checklist_list, ignore_index=True)

    # Convert isoObsDate to timezone-aware UTC datetime
    df['isoObsDate'] = pd.to_datetime(df['isoObsDate'], utc=True)

    # Remove checklists older than 5 days (UTC)
    cutoff_time = pd.Timestamp.now(tz='UTC') - pd.Timedelta(days=report_duration)
    df = df[df['isoObsDate'] >= cutoff_time]

    if df.empty:
        return []

    df = df.sort_values('isoObsDate', ascending=True)
    
    df['locName'] = df['loc'].apply(lambda x: x['locName'])
    df['locID'] = df['loc'].apply(lambda x: x['locId'])
    df['obsDate'] = df['isoObsDate'].dt.strftime('%d/%m/%Y %H:%M')
    
    checklists = df[['subId', 'locID', 'locName', 'userDisplayName', 'obsDate']].values.tolist()

    return checklists

def write_report(html: str, output_file: str) -> None:
    """
    Write the HTML report to disk.

    Args:
        html:        The HTML content to write.
        output_file: The path of the file to write to.
    """
    Path(output_file).parent.mkdir(parents=True, exist_ok=True)

    with open(output_file, "w", encoding="utf-8") as f:
        f.write(html)


def compute_stats(obs: pd.DataFrame) -> dict:
    return {
        "num_observations": len(obs),
        "num_species": obs["speciesCode"].nunique(),
        "num_locations": obs["locName"].nunique(),
        "num_checklists": obs["subId"].nunique(),
        "num_birders": obs["userDisplayName"].nunique(),
    }

def get_regions_config(yaml_file: str) -> dict:
    """Load the YAML config and check the required keys are present."""
    with open(yaml_file, 'r', encoding='utf-8') as file:
        regions_config = yaml.safe_load(file) 

    required = ("ebird_regions", "report_title_region", "report_subtitle", "report_duration")
    missing = [key for key in required if key not in regions_config]
    if missing:
        raise KeyError(f"Missing keys in {yaml_file}: {', '.join(missing)}")

    # Accept a single string as well as a list
    if isinstance(regions_config["ebird_regions"], str):
        regions_config["ebird_regions"] = [regions_config["ebird_regions"]]

    if not regions_config["ebird_regions"]:
        raise ValueError(f"'ebird_regions' in {yaml_file} must contain at least one region")

    return regions_config


def get_species_config(yaml_file: str) -> dict:
    """
    Read species configuration details from yaml config file, return that as dictionary
    """
    with open(yaml_file, 'r', encoding='utf-8') as file:
        bird_config = yaml.safe_load(file) 

    return bird_config


def get_taxon_config(taxon_file: str) -> pd.DataFrame:
    """
    Read eBird taxon file and return as dataframe
    """
    return pd.read_csv(taxon_file)


def get_checklists_obs(checklists, cached_obs: pd.DataFrame) -> pd.DataFrame:
    """
    Query eBird API for checklist observations, skipping any subIds
    already present in cached_obs. Returns combined new + cached observations.
    """
    cached_ids = set()
    if not cached_obs.empty and 'subId' in cached_obs.columns:
        cached_ids = set(cached_obs['subId'].unique())

    new_obs = []
    for checklist in checklists:
        time.sleep(1) # introduce wait because of frequent 'too many requests' errors
        checklist_id = checklist[0]
        if checklist_id in cached_ids:
            continue  # already have this one

        try:
            url = f'https://api.ebird.org/v2/product/checklist/view/{checklist_id}'
            response = requests.get(url, headers=HEADERS)
            response.raise_for_status()
            sub = response.json()

            obs_df = pd.DataFrame.from_records(sub.get('obs'))
            if not obs_df.empty:
                obs_df['subId'] = checklist_id
                obs_df['locName'] = checklist[2]
                obs_df['obsDt'] = sub.get('obsDt')
                obs_df['userDisplayName'] = checklist[3]
                new_obs.append(obs_df)
        except (requests.RequestException, ValueError) as e:
            print(f"Error with checklist {checklist_id}: {e}")
            time.sleep(5)

    print(f"  Checklists: {len(checklists)} total, "
          f"{len(checklists) - len(new_obs)} cached, {len(new_obs)} fetched from API")

    if new_obs:
        new_df = pd.concat(new_obs, ignore_index=True)
        combined = pd.concat([cached_obs, new_df], ignore_index=True) if not cached_obs.empty else new_df
    else:
        combined = cached_obs.copy() if not cached_obs.empty else pd.DataFrame()

    # Keep only subIds still present in the current checklist window (prunes old data)
    current_ids = {c[0] for c in checklists}
    if not combined.empty:
        combined = combined[combined['subId'].isin(current_ids)]

    return combined


def update_obs_taxon(observations: pd.DataFrame, taxon: pd.DataFrame) -> pd.DataFrame:
    """
    Add taxon order, common and scientific names, convert sub-species to species
    and remove non-species records
    """
    # TODO
    # Convert sub-species codes to species code
    observations = observations.merge(taxon[['SPECIES_CODE', 'REPORT_AS']], left_on='speciesCode', right_on='SPECIES_CODE', how='left')
    observations['speciesCode'] = observations['REPORT_AS'].where(
        observations['REPORT_AS'].notna() & observations['REPORT_AS'].ne(''), observations['speciesCode'])
    observations = observations.drop(columns=['REPORT_AS'])

    # Add taxon order, common and scientific name and category (species or not), using taxon csv
    observations['taxon_order'] = observations['speciesCode'].map(taxon.set_index('SPECIES_CODE')['TAXON_ORDER'])
    observations['comName'] = observations['speciesCode'].map(taxon.set_index('SPECIES_CODE')['COMMON_NAME'])
    observations['sciName'] = observations['speciesCode'].map(taxon.set_index('SPECIES_CODE')['SCIENTIFIC_NAME'])
    observations['category'] = observations['speciesCode'].map(taxon.set_index('SPECIES_CODE')['CATEGORY'])

    # Keep only species records
    observations = observations[observations['category'] == 'species']
    
    # Drop category as not needed anymore
    observations = observations.drop('category', axis=1)
    
    return observations


def update_species_config(observations: pd.DataFrame, bird_config: dict) -> pd.DataFrame:
    """
    Populate new rarity field in obs
    Add minimum count for each
    """
    rare_map = {
        species: attrs.get("rarity", "common")
        for species, attrs in bird_config.items()
    }
    observations["rarity"] = observations["comName"].map(rare_map).fillna("normal")
    current_month = datetime.now(ZoneInfo(TIMEZONE)).strftime('%b').lower()
    min_count_lookup = {}
    for species, attrs in bird_config.items():
        min_count = attrs.get('min_count')
        if min_count is None:
            min_count_lookup[species] = 0
        elif isinstance(min_count, dict):
            min_count_lookup[species] = min_count.get(current_month, 0)
        else:
            min_count_lookup[species] = float(min_count)
    observations['min_count'] = observations['comName'].map(min_count_lookup).fillna(0)

    # Update species names using the yaml config - do this last so earlier updates can use the original eBird name as key
    name_map = {
        original_name: config["local_name"]
        for original_name, config in bird_config.items()
        if "local_name" in config
    }
    observations['comName'] = observations['comName'].replace(name_map)
    #    observations['comName'] = observations['comName'].replace(original_name, config['local_name'])
    return observations


def filter_notable_obs(obs: pd.DataFrame, bird_config: dict) -> pd.DataFrame:
    """
    Filter observations to notable ones only:
    - Remove records where count is 'X' (not counted)
    - Remove records where count is below the species min_count for the current month
    - Keep all records for species with no min_count in config
    """
    # Convert count to numeric, coerce X and other non-numeric to NaN
    obs = obs.copy()
    obs['count_numeric'] = pd.to_numeric(obs['howManyStr'], errors='coerce')
    obs = obs[obs['count_numeric'] > 0]

    current_month = datetime.now(ZoneInfo(TIMEZONE)).strftime('%b').lower()

    # Pre-build lookup: display name -> min count for this month
    min_count_lookup = {}
    for species, attrs in bird_config.items():
        display_name = attrs.get('local_name', species)
        min_count = attrs.get('min_count')
        if min_count is None:
            min_count_lookup[display_name] = 0
        elif isinstance(min_count, dict):
            min_count_lookup[display_name] = min_count.get(current_month, 0)
        else:
            min_count_lookup[display_name] = float(min_count)

    min_counts = obs['comName'].map(min_count_lookup).fillna(0)
    obs = obs[obs['count_numeric'] >= min_counts]

    # Deduplicate: where species, date, count and location match, keep one record
    obs = (obs.assign(obs_date_only=pd.to_datetime(obs['obsDt']).dt.date)
         .drop_duplicates(subset=['speciesCode', 'obs_date_only', 'howManyStr', 'locName'])
         .drop(columns=['obs_date_only']))

    # Filter out Merlin obs
    obs = filter_excluded_obs(obs, bird_config)

    return obs
    

# ── Main ──────────────────────────────────────────────────────────────────

def main() -> None:
    """Entry point — orchestrates report generation."""
    print("Starting report generation...")

    if not EBIRD_API_KEY:
        print(f"Error: {EBIRD_API_KEY_NAME} environment variable not set")
        return

    start_time = time.time()
    timestamp = get_timestamp()
    print(f"  Timestamp : {timestamp}")

    regions_config = get_regions_config(REGION_CONFIG_YAML_FILE_NAME)
    species_config = get_species_config(SPECIES_CONFIG_YAML_FILE_NAME)
    taxon = get_taxon_config(TAXON_FILE_NAME)

    checklists = get_recent_checklists(regions_config["ebird_regions"], regions_config.get("report_duration"))

    # Load cache, fetch only new checklists, save updated cache
    cached_obs = load_cached_obs(OBS_CACHE_FILE)
    obs = get_checklists_obs(checklists, cached_obs)
    save_cached_obs(obs, OBS_CACHE_FILE)  # save before any filtering/processing

    obs = update_obs_taxon(obs, taxon)
    obs = update_species_config(obs, species_config)

    # Persist daily obs counts for long-term graphing
    update_daily_counts(obs, DAILY_COUNT_FILE)

    # Update monthly chart
    try:
        generate_monthly_chart(MONTHLY_COUNT_FILE, MONTHLY_CHART)
    except Exception as e:
        print(f"  Warning: Failed to generate monthly chart: {e}")

    duration = time.time() - start_time
    print(f"  Checklists fetched in: {duration:.2f} seconds")

    # Generate all obs report sorted by species
    html = build_html(timestamp, obs, duration, all_page=True, report_title_region=regions_config["report_title_region"], 
                      report_subtitle=regions_config["report_subtitle"])
    write_report(html, OUTPUT_FILE_ALL)
    print(f"  Output (all): {OUTPUT_FILE_ALL}")

    # Generate all obs report grouped by date
    html = build_html(timestamp, obs, duration, group_by="date", all_page=True, report_title_region=regions_config["report_title_region"], 
                      report_subtitle=regions_config["report_subtitle"])
    write_report(html, OUTPUT_FILE_ALL_DATE)
    print(f"  Output (all date): {OUTPUT_FILE_ALL_DATE}")
    
    full_stats = compute_stats(obs)  # before filtering
    
    # Filter only for notable records
    obs_notable = filter_notable_obs(obs, species_config)
    
    html = build_html(timestamp, obs_notable, duration, full_stats=full_stats, group_by="species", 
                      report_title_region=regions_config["report_title_region"], report_subtitle=regions_config["report_subtitle"])
    write_report(html, OUTPUT_FILE_NOTABLE)
    print(f"  Output (notable): {OUTPUT_FILE_NOTABLE}")

    html = build_html(timestamp, obs_notable, duration, full_stats=full_stats, group_by="date", report_title_region=regions_config["report_title_region"], 
                      report_subtitle=regions_config["report_subtitle"])
    write_report(html, OUTPUT_FILE_NOTABLE_DATE)
    
    print("Report generation complete.")


if __name__ == "__main__":
    main()
