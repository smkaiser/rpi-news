# rpi-news

Generate a single-page "newspaper" style PDF of current headlines from configured feeds, optionally auto-printing (e.g., to a Canon G5000) from a Raspberry Pi or Windows workstation.

## Features
- Configurable RSS feed sources with per-source max items and categories
- Simple layout with multi-column flow and automatic category headings
- Single page only (truncates overflow)
- Freshness filtering by age (hours)
- Adjustable typography, columns, margins via YAML config
 - Page fill mode to pack columns fully
 - Optional color image embedding (first enclosure)
 - Configurable serif body font and newspaper-style masthead
- Optional auto-print on Windows (ShellExecute) or Linux (lp/lpr)
- CLI switches override config (output path, max items, auto-print)

## Install
Create/activate a virtual environment then install dependencies:

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## Configuration
Copy `config.example.yml` to `config.yml` and adjust.

Key sections:
- `paper`: layout, fonts, sizes
- `news`: limits and truncation lengths
- `sources`: list of RSS feeds with category mapping
- `layout`: ordering of categories, page title
- `print`: printer behavior
New options:
`paper.story_spacing`, `paper.max_images`, `paper.image_max_height`, and `news.fill_page`.
Masthead options in `layout.masthead` allow setting a custom title (e.g., "Kaiser Central News"), dedicated font (including custom TTF path), size, letter spacing, underline, and date format.

## Usage

```bash
python news_to_pdf.py --config config.yml --output daily.pdf --max-items 28 --auto-print
```

Environment variable overrides:
- `RPI_NEWS_CONFIG`
- `RPI_NEWS_OUTPUT`

Exit codes:
- 0 success
- 1 config/argument error
- 2 feed retrieval error (partial success)
- 3 PDF generation error
- 4 print error

## Windows Printing Notes
The script attempts a direct print. To specify a printer precisely, install `pywin32` (optional) and set `print.printer_name` in config. Without it, it uses the system default.

## Extending
- Add JSON API sources by implementing an additional fetch function
- Add image embedding (e.g., first enclosure) with resizing
- Add caching to reduce network calls
- Add hyphenation or better text justification

## Limitations
- Basic left-aligned text; no full newspaper justification
- Summaries are naïvely truncated by character count
- Single font family; no bold/italic differentiation yet

## License
MIT
