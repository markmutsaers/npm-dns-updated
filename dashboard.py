"""Generates the static services dashboard: concurrent health checks + HTML rendering."""
import concurrent.futures
import requests
from html import escape

from config import DASHBOARD_HTML_PATH
from fsutil import atomic_write
from icons import resolve_icon
from favicon import publish_favicon


def check_service_status(url):
    """Pings the target service domain to check if it returns an HTTP response."""
    try:
        # Accepts any standard HTTP response status code as 'Online'
        res = requests.get(url, timeout=2, verify=False)
        return res.status_code < 500
    except Exception:
        return False


def generate_dashboard_html(services):
    """Generates a responsive dashboard index.html with theme toggle and online status badges."""

    # Check health status concurrently to avoid slowing down sync
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as executor:
        future_to_service = {executor.submit(check_service_status, s["url"]): s for s in services}
        for future in concurrent.futures.as_completed(future_to_service):
            service = future_to_service[future]
            service["is_online"] = future.result()

    groups = {}
    for s in services:
        grp = s.get("group", "General")
        groups.setdefault(grp, []).append(s)

    cards_html = ""
    for group_name, service_list in sorted(groups.items()):
        cards_html += f'<div class="group-title">{escape(group_name)}</div>\n'
        cards_html += '<div class="grid">\n'
        for s in service_list:
            # Label-derived values are untrusted input from container labels; escape before embedding in HTML.
            name = escape(s["name"])
            domain = escape(s["domain"])
            url = escape(s["url"])
            description = escape(s["description"])

            icon = resolve_icon(s["icon"])
            if icon:
                icon_class = "card-icon mono" if icon["mono"] else "card-icon"
                icon_img = f'<img src="{escape(icon["src"])}" class="{icon_class}" alt="">'
            else:
                icon_img = '<div class="card-icon fallback-icon">🔗</div>'
            desc_html = f'<p class="card-desc">{description}</p>' if description else ''

            status_class = "online" if s["is_online"] else "offline"
            status_text = "Online" if s["is_online"] else "Offline"

            cards_html += f'''
            <a href="{url}" target="_blank" rel="noopener noreferrer" class="card">
                <div class="card-header">
                    {icon_img}
                    <div class="card-title-wrap">
                        <div class="card-title">{name}</div>
                        <span class="status-badge {status_class}"><span class="dot"></span>{status_text}</span>
                    </div>
                </div>
                {desc_html}
                <div class="card-url">{domain}</div>
            </a>
            '''
        cards_html += '</div>\n'

    html = f'''<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Local Services Dashboard</title>
    <link rel="icon" href="favicon.ico" sizes="32x32">
    <link rel="icon" href="favicon.svg" type="image/svg+xml">
    <style>
        /* Base / Dark Theme Variables */
        :root {{
            --bg-color: #0f172a;
            --card-bg: #1e293b;
            --card-hover: #334155;
            --text-main: #f8fafc;
            --text-sub: #94a3b8;
            --accent: #38bdf8;
            --border: #334155;
            --online: #22c55e;
            --offline: #ef4444;
            --btn-bg: #334155;
            --icon-invert: 100%;
        }}

        /* Light Theme Overrides */
        [data-theme="light"] {{
            --bg-color: #f8fafc;
            --card-bg: #ffffff;
            --card-hover: #f1f5f9;
            --text-main: #0f172a;
            --text-sub: #64748b;
            --accent: #0284c7;
            --border: #e2e8f0;
            --btn-bg: #e2e8f0;
            --icon-invert: 0%;
        }}

        * {{ box-sizing: border-box; margin: 0; padding: 0; }}

        body {{
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
            background-color: var(--bg-color);
            color: var(--text-main);
            padding: 2rem;
            min-height: 100vh;
            transition: background-color 0.2s ease, color 0.2s ease;
        }}

        header {{
            max-width: 1200px;
            margin: 0 auto 2.5rem auto;
            border-bottom: 1px solid var(--border);
            padding-bottom: 1rem;
            display: flex;
            justify-content: space-between;
            align-items: center;
        }}

        h1 {{ font-size: 1.8rem; font-weight: 700; color: var(--text-main); }}
        p.subtitle {{ color: var(--text-sub); margin-top: 0.3rem; font-size: 0.95rem; }}

        /* Theme Toggle Button */
        .theme-toggle {{
            background-color: var(--btn-bg);
            color: var(--text-main);
            border: 1px solid var(--border);
            padding: 0.5rem 0.8rem;
            border-radius: 8px;
            cursor: pointer;
            font-size: 0.9rem;
            font-weight: 600;
            display: flex;
            align-items: center;
            gap: 0.4rem;
            transition: background-color 0.15s ease, border-color 0.15s ease;
        }}
        .theme-toggle:hover {{
            border-color: var(--accent);
        }}

        main {{ max-width: 1200px; margin: 0 auto; }}

        .group-title {{
            font-size: 1.25rem;
            font-weight: 600;
            color: var(--accent);
            margin: 2rem 0 1rem 0;
            text-transform: uppercase;
            letter-spacing: 0.05em;
        }}
        .group-title:first-child {{ margin-top: 0; }}

        .grid {{
            display: grid;
            grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
            gap: 1.25rem;
        }}

        .card {{
            background-color: var(--card-bg);
            border: 1px solid var(--border);
            border-radius: 10px;
            padding: 1.25rem;
            text-decoration: none;
            color: inherit;
            transition: transform 0.15s ease, background-color 0.15s ease, border-color 0.15s ease;
            display: flex;
            flex-direction: column;
            justify-content: space-between;
        }}
        .card:hover {{
            background-color: var(--card-hover);
            transform: translateY(-2px);
            border-color: var(--accent);
        }}

        .card-header {{ display: flex; align-items: flex-start; gap: 0.8rem; margin-bottom: 0.5rem; }}
        .card-title-wrap {{ flex-grow: 1; }}

        .card-icon {{
            width: 28px;
            height: 28px;
            flex-shrink: 0;
            object-fit: contain;
            margin-top: 2px;
        }}

        /* Monochrome (Simple Icons) fallbacks are black; invert them on the dark theme */
        .card-icon.mono {{
            filter: invert(var(--icon-invert));
            transition: filter 0.2s ease;
        }}

        .fallback-icon {{ font-size: 1.3rem; display: flex; align-items: center; justify-content: center; }}
        .card-title {{ font-size: 1.1rem; font-weight: 600; line-height: 1.3; }}
        .card-desc {{ font-size: 0.85rem; color: var(--text-sub); margin-bottom: 0.8rem; line-height: 1.4; }}
        .card-url {{ font-size: 0.8rem; color: var(--accent); opacity: 0.8; word-break: break-all; margin-top: auto; }}

        /* Status Badges */
        .status-badge {{
            display: inline-flex;
            align-items: center;
            gap: 4px;
            font-size: 0.7rem;
            font-weight: 600;
            text-transform: uppercase;
            padding: 2px 6px;
            border-radius: 12px;
            margin-top: 4px;
        }}
        .status-badge.online {{ background: rgba(34, 197, 94, 0.15); color: var(--online); }}
        .status-badge.offline {{ background: rgba(239, 68, 68, 0.15); color: var(--offline); }}
        .dot {{ width: 6px; height: 6px; border-radius: 50%; }}
        .online .dot {{ background-color: var(--online); }}
        .offline .dot {{ background-color: var(--offline); }}
    </style>
</head>
<body>
    <header>
        <div>
            <h1>Home Network Dashboard</h1>
            <p class="subtitle">Automatically generated overview of running container services</p>
        </div>
        <button class="theme-toggle" id="themeToggle" aria-label="Toggle Theme">
            <span id="themeIcon">🌙</span>
            <span id="themeText">Dark</span>
        </button>
    </header>
    <main>
        {cards_html if cards_html else '<p style="color: var(--text-sub);">No active services discovered yet.</p>'}
    </main>

    <script>
        const toggleBtn = document.getElementById('themeToggle');
        const themeIcon = document.getElementById('themeIcon');
        const themeText = document.getElementById('themeText');

        // Check localStorage or OS preference
        const savedTheme = localStorage.getItem('dashboard-theme');
        const prefersDark = window.matchMedia('(prefers-color-scheme: dark)').matches;

        const initialTheme = savedTheme || (prefersDark ? 'dark' : 'light');
        setTheme(initialTheme);

        toggleBtn.addEventListener('click', () => {{
            const currentTheme = document.documentElement.getAttribute('data-theme') === 'light' ? 'light' : 'dark';
            const newTheme = currentTheme === 'dark' ? 'light' : 'dark';
            setTheme(newTheme);
        }});

        function setTheme(theme) {{
            if (theme === 'light') {{
                document.documentElement.setAttribute('data-theme', 'light');
                themeIcon.textContent = '☀️';
                themeText.textContent = 'Light';
            }} else {{
                document.documentElement.removeAttribute('data-theme');
                themeIcon.textContent = '🌙';
                themeText.textContent = 'Dark';
            }}
            localStorage.setItem('dashboard-theme', theme);
        }}
    </script>
</body>
</html>'''

    publish_favicon()
    atomic_write(DASHBOARD_HTML_PATH, html)
    print(f"Dashboard refreshed at {DASHBOARD_HTML_PATH}")
