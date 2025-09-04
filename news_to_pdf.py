#!/usr/bin/env python3
"""Generate a single-page newspaper style PDF from configured news feeds.

Usage:
  python news_to_pdf.py --config config.yml --output out.pdf --max-items 25 --auto-print

Environment variables:
  RPI_NEWS_CONFIG  path to config file (overridden by --config)
  RPI_NEWS_OUTPUT  output path (overridden by --output)

Exit codes:
  0 success
  1 config or argument error
  2 feed retrieval error (still may produce partial PDF)
  3 PDF generation error
  4 print error
"""
from __future__ import annotations
import os
import sys
import io
import argparse
import textwrap
import logging
from datetime import datetime, timedelta, timezone
from dataclasses import dataclass, field
from typing import List, Optional, Dict, Any, Tuple
import yaml
import feedparser
import requests
from dateutil import parser as dateparser
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import letter, A4
from reportlab.lib.units import inch
from reportlab.lib import utils
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

# ---------------------------------------------------------------------------
# Data Classes
# ---------------------------------------------------------------------------
@dataclass
class Story:
    source: str
    category: str
    title: str
    summary: str
    published: Optional[datetime]
    link: Optional[str] = None
    image_data: Optional[bytes] = None  # raw image bytes (JPEG/PNG)
    image_type: Optional[str] = None    # MIME subtype or extension

@dataclass
class Config:
    paper: Dict[str, Any]
    news: Dict[str, Any]
    sources: List[Dict[str, Any]]
    layout: Dict[str, Any]
    print: Dict[str, Any] = field(default_factory=dict)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
PAGE_SIZES = {
    'letter': letter,
    'a4': A4,
}

def load_config(path: str) -> Config:
    with open(path, 'r', encoding='utf-8') as f:
        data = yaml.safe_load(f)
    return Config(**data)


def fetch_feed(source: Dict[str, Any], freshness: timedelta) -> List[Story]:
    items: List[Story] = []
    max_items = source.get('max_items', 5)
    rss_url = source.get('rss')
    now = datetime.now(timezone.utc)
    if rss_url:
        d = feedparser.parse(rss_url)
        for e in d.entries[:max_items * 3]:  # fetch extra for filtering
            title = (e.get('title') or '').strip()
            summary = (e.get('summary') or e.get('description') or '').strip()
            link = e.get('link')
            published: Optional[datetime] = None
            for key in ('published', 'updated'):
                if key in e:
                    try:
                        published = dateparser.parse(e[key])
                    except Exception:
                        published = None
                    break
            # Filter by freshness if available
            if published and published.tzinfo is None:
                published = published.replace(tzinfo=timezone.utc)
            if published and (now - published) > freshness:
                continue
            # Attempt to locate an image (media:content or enclosure)
            image_data = None
            image_type = None
            media_candidates = []
            # feedparser flattens media content sometimes
            for key in ('media_content', 'links', 'enclosures'):
                val = e.get(key)
                if isinstance(val, list):
                    media_candidates.extend(val)
            # Some feeds store thumbnails
            thumb = e.get('media_thumbnail')
            if isinstance(thumb, list):
                media_candidates.extend(thumb)
            session = requests.Session()
            for m in media_candidates:
                if not isinstance(m, dict):
                    continue
                url = m.get('url') or m.get('href')
                if not url:
                    continue
                # Heuristic: skip very small icons
                try:
                    resp = session.get(url, timeout=5)
                    if resp.status_code == 200 and int(resp.headers.get('Content-Length', '5000')) > 4000:
                        ctype = resp.headers.get('Content-Type', '')
                        if 'image' in ctype:
                            image_data = resp.content
                            image_type = ctype.split('/')[-1]
                            break
                except Exception:
                    continue

            items.append(Story(
                source=source.get('name', 'Unknown'),
                category=source.get('category', 'general'),
                title=title,
                summary=summary,
                published=published,
                link=link,
                image_data=image_data,
                image_type=image_type,
            ))
            if len(items) >= max_items:
                break
    return items


def wrap_text(text: str, width: int) -> List[str]:
    wrapper = textwrap.TextWrapper(width=width, replace_whitespace=True, drop_whitespace=True)
    lines = []
    for paragraph in text.split('\n'):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        lines.extend(wrapper.wrap(paragraph))
    return lines

# ---------------------------------------------------------------------------
# PDF Layout
# ---------------------------------------------------------------------------

def draw_pdf(stories: List[Story], cfg: Config, output_path: str):
    paper_cfg = cfg.paper
    size_key = paper_cfg.get('size', 'letter').lower()
    page_size = PAGE_SIZES.get(size_key, letter)
    width, height = page_size
    mt = paper_cfg.get('margin_top', 36)
    mb = paper_cfg.get('margin_bottom', 36)
    ml = paper_cfg.get('margin_left', 36)
    mr = paper_cfg.get('margin_right', 36)
    columns = max(1, int(paper_cfg.get('columns', 3)))
    gutter = paper_cfg.get('gutter', 12)
    font_name = paper_cfg.get('body_font_name') or paper_cfg.get('font_name', 'Times-Roman')
    font_size = paper_cfg.get('font_size', 10)
    heading_font_size = paper_cfg.get('heading_font_size', 14)
    subheading_font_size = paper_cfg.get('subheading_font_size', 11)
    line_spacing = paper_cfg.get('line_spacing', 1.15)
    story_spacing = paper_cfg.get('story_spacing', 6)
    max_images = paper_cfg.get('max_images', 1)
    image_max_height = paper_cfg.get('image_max_height', 110)

    column_width = (width - ml - mr - gutter * (columns - 1)) / columns

    c = canvas.Canvas(output_path, pagesize=page_size)
    y_positions = [height - mt]
    for _ in range(columns - 1):
        y_positions.append(height - mt)

    # Group stories by category for headings & ordering
    order = cfg.layout.get('order', [])
    headings = cfg.layout.get('headings', {})
    stories_by_cat: Dict[str, List[Story]] = {}
    for s in stories:
        stories_by_cat.setdefault(s.category, []).append(s)
    # Keep insertion pointer for each category
    cat_indices = {cat:0 for cat in stories_by_cat}

    # Masthead or fallback title banner
    masthead_cfg = cfg.layout.get('masthead', {}) if isinstance(cfg.layout, dict) else {}
    masthead_text = masthead_cfg.get('text') or cfg.layout.get('page_title', 'Daily Brief')
    masthead_font = masthead_cfg.get('font_name', 'Times-Bold')
    masthead_font_path = masthead_cfg.get('font_path')
    masthead_font_size = masthead_cfg.get('font_size', 46)
    letter_spacing = masthead_cfg.get('letter_spacing', 0)
    underline = masthead_cfg.get('underline', False)
    underline_gap = masthead_cfg.get('underline_gap', 4)
    underline_thickness = masthead_cfg.get('underline_thickness', 1)
    show_date = masthead_cfg.get('show_date', True)
    date_format = masthead_cfg.get('date_format', '%Y-%m-%d %H:%M')

    # Register custom TTF if provided
    if masthead_font_path:
        try:
            if not any(f[0] == masthead_font for f in pdfmetrics.getRegisteredFontNames()):
                pdfmetrics.registerFont(TTFont(masthead_font, masthead_font_path))
        except Exception:
            masthead_font_path = None  # fallback silently

    # Draw masthead
    c.setFont(masthead_font, masthead_font_size)
    start_y = height - mt + 4
    x_cursor = ml
    for ch in masthead_text:
        c.drawString(x_cursor, start_y, ch)
        cw = pdfmetrics.stringWidth(ch, masthead_font, masthead_font_size)
        x_cursor += cw + letter_spacing
    # Underline
    if underline:
        underline_y = start_y - underline_gap
        c.setLineWidth(underline_thickness)
        c.line(ml, underline_y, width - mr, underline_y)
    if show_date:
        c.setFont(font_name, font_size)
        date_str = datetime.now().strftime(date_format)
        c.drawRightString(width - mr, start_y + (font_size * 0.3), date_str)

    current_column = 0
    x_starts = [ml + (column_width + gutter) * i for i in range(columns)]
    # Adjust y below masthead block
    y = height - mt - (masthead_font_size * 0.65) - 20

    def advance_column():
        nonlocal current_column, y
        current_column += 1
        if current_column >= columns:
            # No new page allowed; stop drawing
            raise StopIteration
        y = height - mt - 24

    # Prepare linear sequence in desired category order
    linear: List[Story] = []
    for cat in order:
        linear.extend(stories_by_cat.get(cat, []))
    # Append any remaining categories not specified
    for cat, lst in stories_by_cat.items():
        if cat not in order:
            linear.extend(lst)

    images_used = 0
    # Draw stories
    for story in linear:
        try:
            c.setFont(font_name, subheading_font_size)
            title = story.title.strip()
            if not title:
                continue
            title_lines = wrap_text(title, int(column_width / (font_size * 0.55)))
            needed_height = (len(title_lines) * subheading_font_size * line_spacing)
            summary = story.summary.strip()
            if summary:
                c.setFont(font_name, font_size)
                summary_lines = wrap_text(summary, int(column_width / (font_size * 0.55)))
                # Limit summary lines to fit remaining column area gracefully
                max_summary_lines = 12
                summary_lines = summary_lines[:max_summary_lines]
                needed_height += len(summary_lines) * font_size * line_spacing + font_size
            else:
                summary_lines = []
            image_draw_height = 0
            draw_image = False
            if story.image_data and images_used < max_images:
                # Probe image size with reportlab utils
                try:
                    img = utils.ImageReader(io.BytesIO(story.image_data))
                    iw, ih = img.getSize()
                    scale = min(column_width / iw, image_max_height / ih, 1.0)
                    image_draw_height = ih * scale
                    needed_height += image_draw_height + (font_size * 0.3)
                    draw_image = True
                except Exception:
                    draw_image = False
            # Category heading insertion (first time category appears)
            cat_heading = headings.get(story.category)
            if cat_heading and cat_indices[story.category] == 0:
                heading_lines = wrap_text(cat_heading.upper(), int(column_width / (font_size * 0.6)))
                heading_h = len(heading_lines) * heading_font_size * line_spacing + font_size
                needed_height += heading_h
            else:
                heading_lines = []
            # Check space
            if y - needed_height < mb:
                advance_column()
            # Draw
            x = x_starts[current_column]
            if heading_lines:
                c.setFont(font_name, heading_font_size)
                for hl in heading_lines:
                    c.drawString(x, y - heading_font_size, hl)
                    y -= heading_font_size * line_spacing
                y -= font_size * 0.3
            c.setFont(font_name, subheading_font_size)
            for tl in title_lines:
                c.drawString(x, y - subheading_font_size, tl)
                y -= subheading_font_size * line_spacing
            y -= font_size * 0.2
            if draw_image:
                try:
                    img = utils.ImageReader(io.BytesIO(story.image_data))
                    iw, ih = img.getSize()
                    scale = min(column_width / iw, image_max_height / ih, 1.0)
                    new_w, new_h = iw * scale, ih * scale
                    c.drawImage(img, x, y - new_h, width=new_w, height=new_h, preserveAspectRatio=True, mask=None)
                    y -= new_h + font_size * 0.3
                    images_used += 1
                except Exception:
                    pass
            if summary_lines:
                c.setFont(font_name, font_size)
                for sl in summary_lines:
                    c.drawString(x, y - font_size, sl)
                    y -= font_size * line_spacing
                y -= font_size * 0.4
            # Story spacing
            y -= story_spacing
            cat_indices[story.category] += 1
        except StopIteration:
            break
    c.showPage()  # finalize single page (even if partially empty columns)
    c.save()

# ---------------------------------------------------------------------------
# Printing (Windows + cross-platform fallbacks)
# ---------------------------------------------------------------------------

def print_pdf(path: str, printer_name: Optional[str]) -> bool:
    # Windows: use Powershell Start-Process -Verb Print
    if os.name == 'nt':
        # Use rundll32 printui.dll? For simplicity, Start-Process with -Verb Print sends to default printer.
        # If a specific printer is required, use win32print if available.
        try:
            import subprocess
            if printer_name:
                try:
                    import win32print  # type: ignore
                    import win32api  # type: ignore
                    printer = None
                    # Enumerate printers to find match
                    flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
                    printers = win32print.EnumPrinters(flags)
                    for p in printers:
                        if printer_name.lower() in p[2].lower():
                            printer = p[2]
                            break
                    if printer:
                        win32print.SetDefaultPrinter(printer)
                    win32api.ShellExecute(0, "print", path, None, ".", 0)
                    return True
                except ImportError:
                    # Fallback
                    cmd = ["powershell", "-NoProfile", "Start-Process", f"'{path}'", "-Verb", "Print"]
                    subprocess.run(cmd, check=True)
                    return True
            else:
                import subprocess
                cmd = ["powershell", "-NoProfile", "Start-Process", f"'{path}'", "-Verb", "Print"]
                subprocess.run(cmd, check=True)
                return True
        except Exception as e:
            logging.error("Print failed: %s", e)
            return False
    else:
        # POSIX attempt using lp or lpr
        for prog in ("lp", "lpr"):
            from shutil import which
            if which(prog):
                import subprocess
                cmd = [prog]
                if printer_name:
                    cmd += ["-d", printer_name]
                cmd.append(path)
                try:
                    subprocess.run(cmd, check=True)
                    return True
                except Exception as e:
                    logging.error("Print failed with %s: %s", prog, e)
        return False

# ---------------------------------------------------------------------------
# Main logic
# ---------------------------------------------------------------------------

def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Generate single-page news PDF and optionally print.")
    parser.add_argument('--config', '-c', help='Path to config file', default=os.environ.get('RPI_NEWS_CONFIG', 'config.yml'))
    parser.add_argument('--output', '-o', help='Output PDF path', default=os.environ.get('RPI_NEWS_OUTPUT', 'news.pdf'))
    parser.add_argument('--max-items', type=int, help='Override max total items')
    parser.add_argument('--auto-print', action='store_true', help='Print after creation (overrides config print.auto_print)')
    parser.add_argument('--log-level', default='INFO')
    args = parser.parse_args(argv)

    logging.basicConfig(level=getattr(logging, args.log_level.upper(), logging.INFO), format='%(levelname)s %(message)s')

    if not os.path.exists(args.config):
        logging.error("Config file not found: %s", args.config)
        return 1
    try:
        cfg = load_config(args.config)
    except Exception as e:
        logging.error("Failed loading config: %s", e)
        return 1

    freshness_hours = cfg.news.get('freshness_hours', 36)
    freshness = timedelta(hours=freshness_hours)

    all_stories: List[Story] = []
    retrieval_errors = False
    for src in cfg.sources:
        try:
            stories = fetch_feed(src, freshness)
            all_stories.extend(stories)
        except Exception as e:
            logging.warning("Error fetching %s: %s", src.get('name'), e)
            retrieval_errors = True

    # Sort by published desc
    def story_sort_key(s: Story):
        return s.published or datetime.min.replace(tzinfo=timezone.utc)
    all_stories.sort(key=story_sort_key, reverse=True)

    max_items = args.max_items or cfg.news.get('max_items', 30)
    if not cfg.news.get('fill_page', False):
        all_stories = all_stories[:max_items]
    else:
        # If fill_page, fetch extra stories (already have sorted list) — we keep as many as we have.
        pass

    try:
        draw_pdf(all_stories, cfg, args.output)
        logging.info("PDF written: %s", args.output)
    except Exception as e:
        logging.error("PDF generation error: %s", e)
        return 3

    auto_print = args.auto_print or cfg.print.get('auto_print')
    if auto_print:
        success = print_pdf(args.output, cfg.print.get('printer_name'))
        if not success:
            return 4
        logging.info("Print dispatched")

    if retrieval_errors:
        return 2
    return 0

if __name__ == '__main__':
    sys.exit(main())
