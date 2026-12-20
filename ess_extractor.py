
import json
import re
from pathlib import Path
from datetime import datetime, timezone

from playwright.sync_api import sync_playwright

OUTPUT_DIR = Path("ESS_Migration")
PROFILE_DIR = Path("fusion_profile")
OUTPUT_DIR.mkdir(exist_ok=True)


# JavaScript runs inside the actual Fusion page DOM.
DOM_EXTRACTOR = r"""
() => {
    const visible = el => {
        const s = getComputedStyle(el);
        const r = el.getBoundingClientRect();
        return s.display !== "none" &&
               s.visibility !== "hidden" &&
               r.width > 0 && r.height > 0;
    };

    const clean = value =>
        (value || "").replace(/\s+/g, " ").trim();

    // Extract visible input controls.
    const controls = Array.from(document.querySelectorAll(
        "input, textarea, select, [role='combobox'], [role='checkbox']"
    )).filter(visible).map(el => {
        let value = "";

        if (el.tagName === "SELECT") {
            value = el.selectedOptions ?
                Array.from(el.selectedOptions).map(o => o.text).join(", ") : "";
        } else if (el.type === "checkbox" || el.type === "radio") {
            value = el.checked;
        } else {
            value = el.value || el.getAttribute("aria-valuetext") || "";
        }

        return {
            tag: el.tagName,
            type: el.type || "",
            name: el.name || "",
            id: el.id || "",
            value: value,
            placeholder: el.getAttribute("placeholder") || "",
            aria_label: el.getAttribute("aria-label") || "",
            title: el.getAttribute("title") || "",
            disabled: !!el.disabled,
            read_only: !!el.readOnly
        };
    });

    // Extract table and grid rows.
    const rows = [];
    const seen = new Set();

    const rowElements = document.querySelectorAll(
        "tr, [role='row']"
    );

    rowElements.forEach(row => {
        if (!visible(row)) return;

        const cells = Array.from(row.querySelectorAll(
            "th, td, [role='gridcell'], [role='columnheader']"
        )).filter(visible).map(cell => clean(cell.innerText));

        const rowText = clean(row.innerText);
        if (!rowText) return;

        const key = rowText + "|" + cells.join("|");
        if (seen.has(key)) return;
        seen.add(key);

        rows.push({
            cells: cells,
            text: rowText
        });
    });

    // Capture label-like elements and their nearest useful container.
    const labels = [];
    const labelElements = document.querySelectorAll(
        "label, [class*='label'], [class*='Label'], " +
        "[id*='label'], [id*='Label']"
    );

    labelElements.forEach(el => {
        if (!visible(el)) return;

        const labelText = clean(el.innerText || el.textContent);
        if (!labelText || labelText.length > 150) return;

        const parent = el.parentElement;
        const grandparent = parent ? parent.parentElement : null;

        labels.push({
            label: labelText,
            parent_text: clean(parent ? parent.innerText : ""),
            container_text: clean(grandparent ? grandparent.innerText : "")
        });
    });

    // Collect visible buttons and tabs to help identify page sections.
    const actions = Array.from(document.querySelectorAll(
        "button, [role='button'], [role='tab'], a"
    )).filter(visible).map(el => clean(el.innerText || el.getAttribute("aria-label")))
      .filter(Boolean);

    return {
        page_title: document.title,
        page_url: location.href,
        page_text: document.body.innerText || "",
        controls: controls,
        rows: rows,
        labels: labels,
        actions: actions
    };
}
"""


def safe_name(value):
    value = re.sub(r"[^A-Za-z0-9_-]+", "_", value)
    return value.strip("_")[:100] or "ESS_Job"


def capture_all_frames(page):
    """Capture the main page and accessible child frames."""

    results = []

    for index, frame in enumerate(page.frames):
        try:
            data = frame.evaluate(DOM_EXTRACTOR)
            data["frame_index"] = index
            data["frame_name"] = frame.name
            results.append(data)
        except Exception as exc:
            results.append({
                "frame_index": index,
                "frame_name": frame.name,
                "extraction_error": str(exc)
            })

    return results


def main():
    fusion_url = input(
        "Enter Fusion DEV home URL: "
    ).strip()

    job_name = input(
        "Enter the ESS job name: "
    ).strip()

    sections = {}

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE_DIR),
            headless=False,
            viewport={"width": 1600, "height": 1000}
        )

        page = context.pages[0] if context.pages else context.new_page()

        page.goto(
            fusion_url,
            wait_until="domcontentloaded",
            timeout=120000
        )

        print("\nLog in normally using your authorized account.")
        print("Open the ESS Job Definition you want to extract.")

        input("\nWhen the GENERAL section is open, press ENTER...")

        sections["general"] = capture_all_frames(page)

        print("\nSelect the Parameters tab in Fusion.")
        input("When the Parameters table is visible, press ENTER...")

        sections["parameters"] = capture_all_frames(page)

        print("\nSelect the User Properties tab in Fusion.")
        input("When the User Properties table is visible, press ENTER...")

        sections["user_properties"] = capture_all_frames(page)

        result = {
            "schema_version": "1.0",
            "job_name_entered": job_name,
            "source_environment": "DEV",
            "extraction_method": "Playwright DOM",
            "extracted_at_utc": datetime.now(
                timezone.utc
            ).isoformat(),
            "extraction_complete": False,
            "validation_required": True,
            "sections": sections
        }

        filename = OUTPUT_DIR / (
            safe_name(job_name) + ".json"
        )

        filename.write_text(
            json.dumps(result, indent=2, ensure_ascii=False),
            encoding="utf-8"
        )

        print("\n====================================")
        print("DOM EXTRACTION FINISHED")
        print("====================================")
        print("Output:", filename.resolve())

        for section, frames in sections.items():
            print(f"\n{section.upper()}")

            for frame in frames:
                if "extraction_error" in frame:
                    print("Frame error:", frame["extraction_error"])
                else:
                    print("Frame:", frame.get("frame_name"))
                    print("Table rows:", len(frame.get("rows", [])))
                    print("Controls:", len(frame.get("controls", [])))
                    print("Labels:", len(frame.get("labels", [])))

        input("\nPress ENTER to close the browser...")
        context.close()


if __name__ == "__main__":
    main()
