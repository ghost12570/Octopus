# -*- coding: utf-8 -*-
"""
CalendarInspector - Outlook Calendar Event Fetcher with Meeting Link Extraction
This script retrieves outlook calendar appointments for a specific day or a date range,
and extracts online meeting join links (like Microsoft Teams, Webex, Zoom) from meeting body.
"""

import datetime
import json
import sys
import re
import argparse
from typing import Dict, List, Tuple, Any

try:
    import win32com.client
except ImportError:
    print(json.dumps({"success": False, "error": "win32com module is not installed. Please run 'pip install pywin32' in the active virtual environment."}))
    sys.exit(1)

def parse_arguments() -> argparse.Namespace:
    """Parse command line arguments."""
    parser = argparse.ArgumentParser(description="Fetch Outlook calendar events with links for a specified date.")
    parser.add_argument(
        "--date", 
        type=str, 
        default="today", 
        help="Target date in YYYY-MM-DD format, or 'today' / 'tomorrow' / 'yesterday'."
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output the results in strict JSON format."
    )
    return parser.parse_args()

def resolve_target_date(date_str: str) -> datetime.date:
    """Resolve user dynamic date description into a standard date object."""
    today = datetime.date.today()
    if date_str.lower() == "today":
        return today
    elif date_str.lower() == "tomorrow":
        return today + datetime.timedelta(days=1)
    elif date_str.lower() == "yesterday":
        return today - datetime.timedelta(days=1)
    else:
        try:
            return datetime.datetime.strptime(date_str, "%Y-%m-%d").date()
        except ValueError:
            # Fallback to today if formatting fails
            return today

def extract_meeting_link(body: str) -> str:
    """
    Search the meeting body text for online meeting join links (Teams, Webex, Zoom).
    Excludes system help / dial-in / reference links.
    """
    if not body:
        return ""
        
    # Regex patterns for common meeting URLs
    # 1. Teams: looks for meetup-join or direct meet URLs
    # 2. Webex: *.webex.com/meet or *.webex.com/join etc.
    # 3. Zoom: *.zoom.us/j/ or *.zoom.us/my/
    patterns = [
        r"https://teams\.microsoft\.com/(?:l/meetup-join|meet)/[^\s<>\"'\)\(]+",
        r"https://[a-zA-Z0-9-]+\.webex\.com/[^\s<>\"'\)\(]+",
        r"https://[a-zA-Z0-9-]+\.zoom\.us/[^\s<>\"'\)\(]+"
    ]
    
    for pattern in patterns:
        matches = re.findall(pattern, body, re.IGNORECASE)
        for url in matches:
            # Skip noise links
            if any(noise in url.lower() for noise in ["dialin", "aka.ms", "support", "help", "telephony"]):
                continue
            return url
            
    return ""

def fetch_outlook_meetings(target_date: datetime.date) -> Tuple[bool, Any]:
    """Connect to Outlook and retrieve meetings for the target date."""
    try:
        # Initialize Outlook MAPI Namespace
        outlook = win32com.client.Dispatch("Outlook.Application")
        ns = outlook.GetNamespace("MAPI")
        
        # 9 represents olFolderCalendar (Outlook calendar folder constant)
        calendar_folder = ns.GetDefaultFolder(9)
        items = calendar_folder.Items
        
        # Enable sorting and recurrences handling
        items.Sort("[Start]")
        items.IncludeRecurrences = True
        
        # Construct filter range (from 00:00 to 23:59 of target date)
        start_dt_str = datetime.datetime.combine(target_date, datetime.time.min).strftime("%Y-%m-%d %H:%M")
        end_dt_str = datetime.datetime.combine(target_date, datetime.time.max).strftime("%Y-%m-%d %H:%M")
        
        # Filter condition: meeting starts before end of day AND ends after start of day
        filter_str = f"[Start] <= '{end_dt_str}' AND [End] >= '{start_dt_str}'"
        restricted_items = items.Restrict(filter_str)
        
        meetings_list = []
        for item in restricted_items:
            try:
                # Capture standard appointment attributes
                subject = getattr(item, "Subject", "No Subject")
                location = getattr(item, "Location", "")
                organizer = getattr(item, "Organizer", "")
                is_all_day = getattr(item, "AllDayEvent", False)
                body = getattr(item, "Body", "")
                
                # Fetch timezone-aware or local starts and ends
                start_val = item.Start
                end_val = item.End
                
                # Format localized time output string
                start_str = start_val.strftime("%Y-%m-%d %H:%M") if hasattr(start_val, "strftime") else str(start_val)
                end_str = end_val.strftime("%Y-%m-%d %H:%M") if hasattr(end_val, "strftime") else str(end_val)
                
                # Extract online meeting join link from body
                meeting_link = extract_meeting_link(body)
                
                meetings_list.append({
                    "subject": subject,
                    "start": start_str,
                    "end": end_str,
                    "location": location,
                    "organizer": str(organizer),
                    "is_all_day": is_all_day,
                    "link": meeting_link
                })
            except Exception:
                # Skip non-appointment elements or corrupted entries silently
                continue
                
        return True, meetings_list
    except Exception as e:
        return False, str(e)

def format_human_readable(target_date: datetime.date, meetings: List[Dict[str, Any]]) -> str:
    """Format meeting events into an elegant markdown text report with join links."""
    title = f"📅 Outlook Meetings on {target_date.strftime('%Y-%m-%d')} ({target_date.strftime('%A')})"
    lines = [f"## {title}\n"]
    
    if not meetings:
        lines.append("🎉 Cheers! No meetings found for this day. Time to focus or relax! 🌴")
        return "\n".join(lines)
        
    lines.append(f"Found **{len(meetings)}** items:\n")
    
    for idx, meeting in enumerate(meetings, 1):
        status_tag = "🕒"
        if meeting["is_all_day"]:
            status_tag = "📆 [All Day]"
            
        lines.append(f"{idx}. **{meeting['subject']}**")
        lines.append(f"   - {status_tag} **Time**: {meeting['start']} - {meeting['end']}")
        if meeting["location"]:
            lines.append(f"   - 📍 **Location**: `{meeting['location']}`")
        if meeting["organizer"]:
            lines.append(f"   - 👤 **Organizer**: {meeting['organizer']}")
        if meeting["link"]:
            lines.append(f"   - 🔗 **Meeting Link**: [Join Meeting (加入会议)]({meeting['link']})")
        lines.append("") # Empty line for padding
        
    return "\n".join(lines)

def main():
    args = parse_arguments()
    target_date = resolve_target_date(args.date)
    
    success, result = fetch_outlook_meetings(target_date)
    
    if args.json:
        if success:
            output = {"success": True, "date": str(target_date), "meetings": result}
        else:
            output = {"success": False, "error": result}
        print(json.dumps(output, ensure_ascii=False, indent=2))
    else:
        if success:
            print(format_human_readable(target_date, result))
        else:
            print(f"❌ Error fetching calendar events: {result}")
            sys.exit(1)

if __name__ == "__main__":
    main()