# ── Standard library imports ───────────────────────────────────────────────
import datetime
import html
import pandas as pd
import urllib.parse

EBIRD_CHECKLIST_BASE_URL = "https://ebird.org/checklist/"
EBIRD_SPECIES_BASE_URL = "https://ebird.org/species/"
MAX_COMMENT_LENGTH = 210
TRUNCATION_ELLIPSIS = "[...]"

RARITY_COLOURS = {
    "high":   "#e60000",
    "medium": "#cc8800",
    "normal": "#000000",
}

CHECKLIST_ICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 24 24" '
    'fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">'
    '<path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>'
    '<polyline points="15 3 21 3 21 9"/>'
    '<line x1="10" y1="14" x2="21" y2="3"/>'
    '</svg>'
)

CAMERA_ICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" '
    'fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
    '<path d="M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z"/>'
    '<circle cx="12" cy="13" r="4"/>'
    '</svg>'
)

def build_highlight_species_html(obs_df: pd.DataFrame) -> str:
    """Build a compact highlights block for rare species, or empty string if none."""
    parts = []
    for rarity in ["high", "medium"]:
        names_list = (
            obs_df[obs_df["rarity"] == rarity]
            .drop_duplicates(subset=["comName"])
            .sort_values(["taxon_order", "comName"])["comName"]
            .tolist()
        )
        if names_list:
            names = html.escape(", ".join(names_list))
            parts.append(f'<div class="hl-row {rarity}">{names}</div>')

    if not parts:
        return ""

    inner = "\n".join(parts)
    return f'''<div class="highlights">
      <div class="hl-heading">Highlight species</div>
      {inner}
    </div>'''


def _build_observation_row_html(row, has_comments: bool) -> str:
    """Build a single <li> for an observation row. Used by both grouping modes."""
    comment_html = ""
    if has_comments:
        val = getattr(row, "comments", None)
        if pd.notna(val) and str(val).strip():
            comment = str(val).strip()
            if len(comment) > MAX_COMMENT_LENGTH:
                comment = comment[:MAX_COMMENT_LENGTH - len(TRUNCATION_ELLIPSIS)] + TRUNCATION_ELLIPSIS
            escaped_comment = html.escape(comment)
            comment_html = f' <span class="obs-comment">"{escaped_comment}"</span>'

    checklist_url = f"{EBIRD_CHECKLIST_BASE_URL}{urllib.parse.quote(str(row.subId))}"
    checklist_icon = (
        f'<a class="checklist-link" href="{checklist_url}" '
        f'target="_blank" rel="noopener noreferrer" title="View eBird checklist">'
        f'{CHECKLIST_ICON_SVG}</a>'
    )

    media_html = ""
    media_val = getattr(row, "mediaCounts", None)
    if media_val is not None and str(media_val).strip() not in ("", "nan"):
        photos_url = f"{checklist_url}?view=photos"
        media_html = (
            f'<a class="media-link" href="{photos_url}" '
            f'target="_blank" rel="noopener noreferrer" title="View media">'
            f'{CAMERA_ICON_SVG}</a>'
        )

    return checklist_icon, media_html, comment_html


def _build_observations_by_species(obs_df: pd.DataFrame, has_comments: bool) -> str:
    """Build the observations HTML grouped by species (original behaviour)."""
    species_sections = []
    grouped_by_species = obs_df.groupby("speciesCode")
    species_order = (
        grouped_by_species["taxon_order"]
        .first()
        .sort_values()
        .index
    )

    for species_code in species_order:
        group = grouped_by_species.get_group(species_code)
        group_sorted = group.sort_values("obsDt", ascending=False)

        first = group_sorted.iloc[0]
        com_name = html.escape(first["comName"])
        sci_name = html.escape(first["sciName"])
        rarity = first.get("rarity", "normal")
        threshold = first.get("min_count", 0)
        name_colour = RARITY_COLOURS.get(rarity, RARITY_COLOURS["normal"])

        threshold_html = f' <sup class="min-count">{int(threshold)}+</sup>' if threshold > 1 else ""

        row_html_parts = []
        for row in group_sorted.itertuples():
            checklist_icon, media_html, comment_html = _build_observation_row_html(row, has_comments)
            row_html_parts.append(f"""<li>
                {row.obsDt.strftime('%d/%m/%y')} {html.escape(row.locName)} <strong>{html.escape(str(row.howManyStr))}</strong> ({html.escape(row.userDisplayName)}){comment_html}{media_html}{checklist_icon}</li>""")

        rows = "\n".join(row_html_parts)

        species_url = f"{EBIRD_SPECIES_BASE_URL}{urllib.parse.quote(species_code)}"
        species_links_html = f"""
                <div class="species-dropdown">
                <div class="species-dropdown-label">More info</div>
                <a href="{species_url}" target="_blank" rel="noopener noreferrer">eBird</a>
            </div>
        """
        species_sections.append(f"""
            <div class="species-block">
                <h4 class="species-name" style="color: {name_colour};">
                    <span class="species-link-wrapper">
                        <span class="species-name-link">{com_name}</span>
                        {species_links_html}
                    </span>
                    <span class="sci-name">({sci_name}){threshold_html}</span>
                </h4>
                <ul class="observation">{rows}</ul>
            </div>
        """)

    return "\n".join(species_sections)


def _build_observations_by_date(obs_df: pd.DataFrame, has_comments: bool) -> str:
    """Build the observations HTML grouped by date (most recent first),
    with sightings within each date sorted by taxon_order."""
    date_sections = []

    # Extract just the date part for grouping
    obs_df = obs_df.copy()
    obs_df["_obs_date"] = obs_df["obsDt"].dt.date

    # Iterate dates most-recent first
    for obs_date in sorted(obs_df["_obs_date"].unique(), reverse=True):
        day_group = obs_df[obs_df["_obs_date"] == obs_date]

        # Sort by taxon_order within the day
        day_group = day_group.sort_values("taxon_order")

        date_label = obs_date.strftime("%d/%m/%Y")

        row_html_parts = []
        for row in day_group.itertuples():
            com_name = html.escape(row.comName)
            rarity = getattr(row, "rarity", "normal")
            name_colour = RARITY_COLOURS.get(rarity, RARITY_COLOURS["normal"])

            checklist_icon, media_html, comment_html = _build_observation_row_html(row, has_comments)

            species_url = f"{EBIRD_SPECIES_BASE_URL}{urllib.parse.quote(row.speciesCode)}"
            species_links_html = f"""
                <div class="species-dropdown">
                    <div class="species-dropdown-label">More info</div>
                    <a href="{species_url}" target="_blank" rel="noopener noreferrer">eBird</a>
                </div>
            """

            # Bold only for rare/notable species; normal weight for everyday sightings
            name_weight = "600" if rarity in ("high", "medium") else "normal"

            row_html_parts.append(f"""<li>
                <span class="species-link-wrapper">
                    <span class="species-name-link" style="color: {name_colour}; font-weight: {name_weight};">{com_name}</span>
                    {species_links_html}
                </span>
                &nbsp;<strong>{html.escape(str(row.howManyStr))}</strong>
                {html.escape(row.locName)}
                ({html.escape(row.userDisplayName)}){comment_html}{media_html}{checklist_icon}</li>""")

        rows = "\n".join(row_html_parts)

        date_sections.append(f"""
            <div class="species-block">
                <h4 class="species-name" style="color: #000;">
                    {date_label}
                </h4>
                <ul class="observation">{rows}</ul>
            </div>
        """)

    return "\n".join(date_sections)


def build_html(
    timestamp: str,
    obs_df: pd.DataFrame,
    duration: float,
    report_title_region: str,
    report_subtitle: str,
    full_stats: dict = None,
    group_by: str = "species",   # "species" | "date"
    all_page: bool = False,
) -> str:
    """
    Generate html report using data in input data frame.

    Parameters
    ----------
    timestamp  : str
        Human-readable timestamp for the report header.
    obs_df     : pd.DataFrame
        Observations data frame.
    duration   : float
        Time taken to fetch data, shown in footer.
    full_stats : dict, optional
        If provided, the report is rendered in "notable" mode with aggregate stats.
    group_by   : {"species", "date"}
        Controls how the Recent Sightings section is organised.
        "species" (default) – one block per species, observations listed under each.
        "date"              – one block per date (most recent first), observations
                             sorted by taxon order within each date.
    report_title_region : str
        The title of the region the report covers.
    report_subtitle : str
        The subtitle for the report, the sub-regions included in the region.

    Return html string that can be written to file.
    """
    if group_by not in ("species", "date"):
        raise ValueError(f"group_by must be 'species' or 'date', got {group_by!r}")

    is_notable = full_stats is not None

    num_observations = len(obs_df)
    num_species = obs_df["speciesCode"].nunique()

    highlights_html = ""
    if is_notable:
        highlights_html = build_highlight_species_html(obs_df)
        s = full_stats
        summary_html = f"""
        <div class="stats-container">
            <div class="stat-box">
                <div class="stat-number">{num_observations}</div>
                <div class="stat-label">Records</div>
            </div>
            <div class="stat-box">
                <div class="stat-number">{num_species}</div>
                <div class="stat-label">Species</div>
            </div>
        </div>
        {highlights_html}
        <p class="full-stats-prose">In total <b>{s['num_observations']}</b> observations of <b>{s['num_species']}</b> species 
        were recorded across <b>{s['num_locations']}</b> locations, based on <b>{s['num_checklists']}</b> checklists 
        submitted by <b>{s['num_birders']}</b> birders.</p>
        """
    else:
        summary_html = f"""
        <div class="stats-container">
            <div class="stat-box">
                <div class="stat-number">{obs_df["subId"].nunique()}</div>
                <div class="stat-label">Checklists</div>
            </div>
            <div class="stat-box">
                <div class="stat-number">{num_observations}</div>
                <div class="stat-label">Total records</div>
            </div>
            <div class="stat-box">
                <div class="stat-number">{num_species}</div>
                <div class="stat-label">Species</div>
            </div>
            <div class="stat-box">
                <div class="stat-number">{obs_df["locName"].nunique()}</div>
                <div class="stat-label">Locations</div>
            </div>
            <div class="stat-box">
                <div class="stat-number">{obs_df["userDisplayName"].nunique()}</div>
                <div class="stat-label">Birders</div>
            </div>
        </div>
        """

    # --- Prepare data frame -----------------------------------------------
    obs_df = obs_df.copy()
    obs_df["obsDt"] = pd.to_datetime(obs_df["obsDt"])

    has_comments = "comments" in obs_df.columns
    if not has_comments:
        print("Warning: 'comments' column not found in data — observation comments will be omitted from the report.")

    # --- Build the observations block based on group_by --------------------
    if group_by == "date":
        observations_html = _build_observations_by_date(obs_df, has_comments)
        if all_page:
            sightings_subtitle = "All eBird sightings from the past 5 days. Includes unverified records."
            sort_toggle_html = (
                'Sort by '
                '<span class="sort-active">Date</span>'
                '<span class="sort-divider">|</span>'
                '<a href="birds_all.html">Species</a>'
            )
        else:
            sightings_subtitle = "Notable eBird sightings from the past 5 days. Includes unverified records."
            sort_toggle_html = (
                'Sort by '
                '<span class="sort-active">Date</span>'
                '<span class="sort-divider">|</span>'
                '<a href="index.html">Species</a>'
            )
    else:
        observations_html = _build_observations_by_species(obs_df, has_comments)
        if all_page:
            sightings_subtitle = "All eBird sightings from the past 5 days. Includes unverified records."
            sort_toggle_html = (
                'Sort by '
                '<span class="sort-active">Species</span>'
                '<span class="sort-divider">|</span>'
                '<a href="birds_all_date.html">Date</a>'
            )
        else:
            sightings_subtitle = "Notable eBird sightings from the past 5 days. Includes unverified records."
            sort_toggle_html = (
                'Sort by '
                '<span class="sort-active">Species</span>'
                '<span class="sort-divider">|</span>'
                '<a href="obs_date.html">Date</a>'
            )

    accessed_date = datetime.date.today().strftime("%B %d, %Y")
    report_title_region = html.escape(report_title_region)
    report_subtitle = html.escape(report_subtitle)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
    <!-- Google tag (gtag.js) -->
    <script async src="https://www.googletagmanager.com/gtag/js?id=G-8QKTPZBJK7"></script>
    <script>
      window.dataLayer = window.dataLayer || [];
      function gtag(){{dataLayer.push(arguments);}}
      gtag('js', new Date());
    
      gtag('config', 'G-8QKTPZBJK7');
    </script>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{report_title_region} eBird Recent Sightings Report</title>
    <style>
        body {{
            -webkit-text-size-adjust: 100%;
            text-size-adjust: 100%;
            font-family: Arial, sans-serif;
            max-width: 1400px;
            margin: 20px auto;
            padding: 0 4px;
            background: #f5f5f5;
            color: #333;
        }}
        header {{
            background: #4FA8D8;
            color: white;
            padding: 24px 32px;
            border-radius: 8px;
            margin-bottom: 24px;
        }}
        header h1 {{ margin: 0 0 4px; font-size: 28px; }}
        header p  {{ margin: 0; opacity: 0.8; font-size: 14px; }}
        .card {{
            background: white;
            border-radius: 8px;
            padding: 16px;
            margin-bottom: 16px;
            box-shadow: 0 1px 3px rgba(0,0,0,0.08);
        }}
        .card h2 {{ margin: 0 0 12px; font-size: 18px; color: #4FA8D8; }}
        .stats-container {{
            display: flex;
            gap: 24px;
            margin-bottom: 16px;
        }}
        .stat-box {{
            flex: 1;
            background: #E8F4F8;
            border-left: 4px solid #4FA8D8;
            padding: 10px 14px;
            border-radius: 4px;
        }}
        .stat-number {{
            font-size: 22px;
            font-weight: bold;
            color: #4FA8D8;
            margin-bottom: 8px;
        }}
        .stat-label {{
            font-size: 14px;
            color: #666;
        }}
        .timestamp {{ font-size: 14px; color: #666; }}
        .observation {{
            list-style: none;
            padding-left: 20px;
            margin: 0;
        }}
        .observation li::before {{
            content: "•";
            color: #ccc;
            font-size: 12px;
            display: inline-block;
            width: 1em;
            margin-left: -1em;
        }}
        .species-name {{
            font-size: 14px;
            font-weight: 600;
            margin: 16px 0 2px 0;
            padding-bottom: 4px;
            border-bottom: 1px solid #e0e0e0;
        }}
        .sci-name {{
            font-style: italic;
            font-weight: normal;
            color: #666;
            font-size: 13px;
        }}
        .full-stats-prose {{ 
            font-size: 14px;
            color: #555;
            margin: 4px 0 16px;
            line-height: 1.5;
        }}     
        .observation li {{
            padding: 3px 0;
            font-size: 14px;
        }}
        .report-summary-subtitle {{
            margin: -8px 0 16px;
            font-size: 14px;
            color: #888;
        }}
        .obs-comment {{
            color: #999;
            font-style: italic;
            font-size: 13px;
        }}
        .checklist-link {{
            color: #4FA8D8;
            text-decoration: none;
            font-size: 13px;
            margin-left: 4px;
            opacity: 0.7;
            transition: opacity 0.15s;
        }}
        .checklist-link:hover {{
            opacity: 1;
        }}
        .checklist-link svg {{
            vertical-align: middle;
            position: relative;
            top: -1px;
        }}
        .species-dropdown.open {{
            display: block;
        }}
        .species-name-link {{
            color: inherit;
            text-decoration: none;
            border-bottom: 1px dashed transparent;
            transition: border-color 0.15s;
            cursor: pointer;
        }}
        .species-name-link:hover {{
            border-bottom-color: currentColor;
        }}
        .species-link-wrapper {{
            position: relative;
            display: inline-block;
        }}
        .species-dropdown {{
            display: none;
            position: absolute;
            top: 100%;
            left: 0;
            background: white;
            border: 1px solid #e0e0e0;
            border-radius: 6px;
            box-shadow: 0 2px 8px rgba(0,0,0,0.12);
            z-index: 100;
            min-width: 180px;
            padding: 4px 0;
            margin-top: 0px;
        }}
        .species-dropdown a {{
            display: block;
            padding: 7px 14px;
            font-size: 13px;
            color: #333;
            text-decoration: none;
            white-space: nowrap;
        }}
        .species-dropdown a:hover {{
            background: #f0f0f0;
        }}
        .species-dropdown-label {{
            font-size: 11px;
            color: #999;
            padding: 5px 14px 2px;
            text-transform: uppercase;
            letter-spacing: 0.05em;
        }}
        .highlights {{
            background: #E8F4F8;
            border-left: 4px solid #4FA8D8;
            border-radius: 4px;
            padding: 10px 14px;
            margin-bottom: 16px;
        }}
        .hl-heading {{
            font-size: 12px;
            color: #4FA8D8;
            text-transform: uppercase;
            letter-spacing: 0.04em;
            margin-bottom: 6px;
            font-weight: bold;
        }}
        .hl-row {{
            font-size: 13px;
            line-height: 1.5;
            font-weight: 600;
        }}
        .charts {{
            max-width: 900px;
            width: 100%;
            height: auto;
        }}
        .divider {{ border: none; border-top: 1px solid #f0f0f0; margin: 14px 0; }}
        .high {{ color: #e60000; }}
        .medium {{ color: #cc8800; }}
        .media-link {{
            color: #4FA8D8;
            text-decoration: none;
            font-size: 13px;
            margin-left: 4px;
            opacity: 0.75;
            transition: opacity 0.15s;
        }}
        .media-link:hover {{
            opacity: 1;
        }}
        .media-link svg {{
            vertical-align: middle;
            position: relative;
            top: -1px;
        }}
        footer {{
            text-align: center;
            font-size: 12px;
            color: #999;
            margin-top: 32px;
        }}
        .sort-toggle {{
            font-size: 13px;
            color: #888;
            margin: 0 0 14px;
        }}
        .sort-toggle a {{
            color: #4FA8D8;
            text-decoration: none;
        }}
        .sort-toggle a:hover {{
            text-decoration: underline;
        }}
        .sort-active {{
            font-weight: bold;
            color: #333;
        }}
        .sort-divider {{
            margin: 0 6px;
            color: #ccc;
        }}
    </style>
</head>
<body>
    <header>
        <h1>{report_title_region} eBird Recent Sightings Report</h1>
        <p>{report_subtitle}</p>
    </header>
    <div class="card">
        <h2>Report Summary</h2>
        <p class="report-summary-subtitle">{sightings_subtitle}</p>
        {summary_html}
        <p class="timestamp">Last updated: <strong>{timestamp}</strong></p>
    </div>
    <div class="card">
        <h2>Recent Sightings</h2>
        <p class="sort-toggle">{sort_toggle_html}</p>
        {observations_html}
    </div>
<img class="charts" src="monthly_chart.png">
    <footer>
        eBird. 2021. eBird: An online database of bird distribution and abundance [web application]. eBird, Cornell Lab of Ornnithology, Ithaca, New York. Available: http://www.ebird.org. (Accessed: {accessed_date}).<br><br>
        Generated automatically by GitHub Actions<br>
    </footer>
    <script>
        document.querySelectorAll('.species-name-link').forEach(function(el) {{
            el.addEventListener('click', function(e) {{
                e.stopPropagation();
                var dropdown = el.closest('.species-link-wrapper').querySelector('.species-dropdown');
                var isOpen = dropdown.classList.contains('open');
                document.querySelectorAll('.species-dropdown.open').forEach(function(d) {{
                    d.classList.remove('open');
                }});
                if (!isOpen) {{
                    dropdown.classList.add('open');
                }}
            }});
        }});

        document.addEventListener('click', function() {{
            document.querySelectorAll('.species-dropdown.open').forEach(function(d) {{
                d.classList.remove('open');
            }});
        }});
    </script>
</body>
</html>"""
