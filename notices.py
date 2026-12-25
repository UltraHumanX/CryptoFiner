"""Two-line editor copy. Event identifiers and diagnostic details stay intact."""

# title, fallback detail, atlas glyph, optional local action
EVENTS = {
    "A01": ("Compare Enabled", "Drag the divider to compare.", "arrow_left_right", None),
    "A03": ("Image Copied to Clipboard", "Paste it into another app.", "check", None),
    "A04": ("Couldn’t Copy Image", "Check clipboard access first.", "error", "copy_image"),
    "A05": ("Image Saved", "Your file is ready.", "download", None),
    "A06": ("Couldn’t Save Image", "Choose a writable folder.", "error", "save_as"),
    "A07": ("Sent to Photoshop", "Review the result in Photoshop.", "upload", "view_ps"),
    "A08": ("Photoshop Unavailable", "Start Photoshop and try again.", "error", "open_ps"),
    "G09": ("Preset Applied", "Your settings are up to date.", "custom_equalizer", None),
    "G10": ("Preset Modified", "Keep a copy of your changes.", "custom_equalizer", "duplicate"),
    "G13": ("Global and Object Effects Reset", "All adjustments are back to their defaults.", "update", None),
    "G15": ("Preset Saved", "You can use it again from Preset.", "check", None),
    "O07": ("Adjustments Applied", "The selected objects are up to date.", "custom_equalizer", None),
    "O08": ("Auto Match Complete", "All objects matched.", "check", None),
    "O09": ("Some Objects Didn’t Match", "Check the unmatched names.", "info", "review"),
    "O10": ("No Matching Objects", "Check the object names first.", "info", "match"),
    "L04": ("Effects Cleared", "The image is back to its original look.", "update", None),
    "L15": ("Object Reset", "This object is back to its default settings.", "update", None),
}
ACTIONS = {
    "render_now":"Render", "passes":"Enable", "install_update":"Update", "camera":"Choose",
    "copy_image":"Retry", "save_as":"Save", "view_ps":"View", "open_ps":"Open",
    "duplicate":"Duplicate", "review":"Review", "match":"Retry", "settings":"Settings",
    "refresh":"Manage", "pick":"Pick", "retry":"Retry", "read_masks":"Retry",
}
RENDER = ("Color Changes While Rendering", "They’ll look right again when it’s done.")
MESSAGES = {
    "Press F12 to render": ("Render First (F12)", "There’s no image to edit yet.", "render", "render_now"),
    "Render first (F12)": ("Render First (F12)", "There’s no image to edit yet.", "render", "render_now"),
    "Missing render passes": ("Missing Render Passes", "Enable passes before rendering.", "stacks", "passes"),
    "Update available": ("Update Available", "A new version is ready.", "download", "install_update"),
    "No active camera": ("No Active Camera", "Pick a camera for this scene.", "render", "camera"),
    "Extracting masks…": ("Extracting Masks…", "Building a mask for each object.", "stacks", None),
    "Cryptomatte missing": ("Cryptomatte Missing", "Press F12 to refresh the masks.", "stacks", "render_now"),
    "Press F12 to refresh the masks.": ("Masks Out of Date", "Press F12 to refresh the masks.", "update", "render_now"),
    "Could not move masks": ("Couldn’t Move Masks", "Your files are still in their original folders.", "stacks", None),
    "Native backend unavailable": ("Native Backend Unavailable", "Using NumPy instead. Edits may take longer.", "error", None),
    "Preset deleted": ("Preset Deleted", "Removed from your presets.", "subtract", None),
    "Cannot delete preset": ("Couldn’t Delete Preset", "Check folder permissions.", "error", None),
    "Adjustments copied": ("Adjustments Copied", "Ready to paste.", "custom_equalizer", None),
    "Adjustments pasted": ("Adjustments Pasted", "The selected objects are up to date.", "custom_equalizer", None),
    "Color already in palette": ("Color Already in Palette", "Choose a different shade.", "dropper", "pick"),
    "Preview still updating": ("Preview Still Updating", "Give it a moment, then try again.", "pause", None),
    "Render changed": ("Render Changed", "Use the latest image.", "update", None),
    "Enable Allow Online Access in Preferences.": ("Online Access Is Off", "Allow online access in Blender.", "info", "settings"),
    "Wait for rendering and mask extraction to finish.": ("Update Check Paused", "Wait for the render and masks to finish.", "pause", None),
    "Catalog changed. Refresh Get Extensions.": ("Catalog Changed", "Refresh the extension list.", "update", "refresh"),
}
COPY_ERRORS = {
    "Keep Blender active and try again.": "Keep Blender in focus.",
    "Clipboard busy. Try again.": "The clipboard is busy.",
    "Clipboard changed. Copy again.": "The clipboard changed.",
    "Render changed. Copy again.": "The render changed.",
    "Mask size differs from the render": "Mask and render sizes differ.",
    "Selection has no visible pixels": "No visible pixels in the selection.",
}

def present(message, detail, error, offer, code):
    """Adapt live data without making each object name or failure a new card."""
    if code in EVENTS:
        title, hint, icon, action = EVENTS[code]
        if code == "A03" and message == "Selection copied":
            title, icon = "Selection Copied", "stacks"
        elif code == "A04":
            if detail == "Check clipboard access and retry.":
                detail = ""
            detail = COPY_ERRORS.get(detail, detail)
        elif code == "O07" and message.endswith(" applied"):
            title = message[:-8] + " Applied"
        if code in {"A03","A04","A05","G09","G15","O07","O08","O09"}:
            hint = detail or hint
        return title, hint, icon, action
    if message in MESSAGES:
        title, hint, icon, action = MESSAGES[message]
        if message in {"Preset deleted","Cannot delete preset","Adjustments copied","Adjustments pasted",
                       "Update available","Missing render passes","Cryptomatte missing"}:
            hint = detail or hint
        return title, hint, icon, action
    if message == "Mask Extraction Failed":
        return message, detail or "Check the render passes.", "error", "read_masks"
    return message, detail or "Check Blender’s report for details.", "error" if error else "info", offer


def validation(error):
    """Keep edits in focus while explaining what the field accepts."""
    if error.startswith("Enter 0 to "):
        return "Value Out of Range", error + "."
    return {
        "Enter six HEX digits": ("Invalid Hex Color", "Use six digits, like #FF536C."),
        "Enter a number": ("Invalid Number", "Type a number, like 1.5."),
        "Enter a finite number": ("Invalid Number", "Use a finite value."),
        "Enter a positive integer": ("Invalid Value", "Use a whole number above zero."),
        "Enter a preset name": ("Missing Preset Name", "Give your preset a name."),
        "Layer unavailable": ("Layer Unavailable", "Select an existing layer."),
        "Picker closed": ("Picker Closed", "Reopen the color picker."),
    }.get(error, ("Check Your Entry", error or "Try another value."))
