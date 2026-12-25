"""Optional end-to-end test against a local instance in key-free mode, using Chrome."""

import csv
import os
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

origin = os.getenv("SITE_URL", "http://127.0.0.1:8000").rstrip("/")
with tempfile.TemporaryDirectory() as tmp, sync_playwright() as p:
    browser = p.chromium.launch(channel="chrome")
    errors = []

    desktop = {"width": 1366, "height": 910}
    phone = {"width": 360, "height": 800}

    def visit(viewport=desktop):
        tab = browser.new_page(viewport=viewport)
        tab.set_default_timeout(15000)
        tab.on("pageerror", lambda err: errors.append(err))
        tab.goto(origin + "/")
        if viewport == phone:
            expect(tab.locator(".demo-hint")).to_be_visible()
            tab.evaluate("document.fonts.ready")
            brand = tab.locator(".signin-bar .brand").bounding_box()
            signup = tab.locator(".signup-link").bounding_box()
            assert brand["x"] + brand["width"] <= signup["x"]
            assert abs(brand["y"] - signup["y"]) < 10
            terms = tab.locator(".terms-note").bounding_box()
            submit = tab.locator(".signin .primary").bounding_box()
            assert terms["y"] + terms["height"] + 10 <= submit["y"]
            expect(tab.locator(".demo-hint")).to_be_in_viewport(ratio=1)
            assert tab.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        tab.get_by_text("Explore live demo").click()
        expect(tab.locator("tbody tr")).to_have_count(8)
        return tab

    def check_mobile_table(tab, width=360):
        tab.set_viewport_size({"width": width, "height": 800})
        table = tab.locator("#ledger table")
        expect(table.locator("thead .folded").first).to_be_attached()
        expect(table.locator("th.amount")).to_be_visible()
        expect(table.locator("th:last-child")).to_be_visible()
        assert table.evaluate("""t => {
            const panel = t.parentElement;
            return panel.scrollWidth <= panel.clientWidth + 1 &&
                [...t.tBodies[0].rows].every(row => {
                    const button = row.lastElementChild.querySelector('button');
                    const box = button.getBoundingClientRect();
                    return box.width > 0 && box.right <= window.innerWidth;
                });
        }""")

    tab = visit(phone)
    check_mobile_table(tab)
    tab.locator("tbody tr:first-child td:last-child button").click()
    expect(tab.locator("#details")).to_be_visible()
    tab.locator("#details .close").click()
    tab.locator("#next").click()
    expect(tab.locator("#page")).to_have_text("2 / 8")
    tab.get_by_role("button", name="Party").click()
    expect(tab.locator("#page")).to_have_text("1 / 8")
    check_mobile_table(tab, 320)
    tab.set_viewport_size(desktop)
    expect(tab.locator("#ledger thead th:visible")).to_have_count(7)
    for ext in ["csv", "txt", "pdf", "voucher", "xlsx"]:
        tab.get_by_text("Upload bills", exact=True).first.click()
        with tab.expect_download() as d:
            tab.locator(f'[href="/samples/{ext}/"]').click()
        path = Path(tmp, d.value.suggested_filename)
        d.value.save_as(path)
        tab.locator("#file").set_input_files(path)
        with tab.expect_response("**/upload/") as result:
            tab.get_by_text("Import file").click()
        print("upload", ext, result.value.json(), flush=True)
        assert result.value.status == 202
        expect(tab.locator("#review-form")).to_be_visible()
        tab.locator("#confirmed").check()
        with tab.expect_response("**/imports/*/") as result:
            tab.locator("#review-form button.primary").click()
        assert result.value.status == 200
        assert result.value.json()["bills"] == {"csv": 3, "xlsx": 4}.get(ext, 1)
        assert result.value.json()["indexed"]
    tab.locator("#search").fill("Bright Works")
    expect(tab.locator("tbody tr")).to_have_count(1)
    tab.locator("tbody tr").first.click()
    expect(tab.locator("#details .paper-type")).to_have_text("Invoice")
    expect(tab.locator("#details .party-name")).to_have_text("Bright Works")
    expect(tab.locator("#details .charge-balance")).to_have_text("INR 2,580.00")
    with tab.expect_download() as d:
        tab.locator("#bill-link").click()
    assert d.value.path().read_bytes().startswith(b"%PDF")
    tab.locator("#change [name=amount]").fill("250.15")
    tab.locator("#change button").click()
    expect(tab.locator("td.amount")).to_have_text("₹2,329.85")
    tab.locator("tbody tr").first.click()
    expect(tab.locator("#details .charge-paid")).to_have_text("250.15")
    expect(tab.locator("#details .charge-balance")).to_have_text("INR 2,329.85")
    # Reopen immediately, even if the table refresh is still in flight.
    for amount in ("10", "15"):
        tab.locator("#change [name=action]").select_option("dispute")
        tab.locator("#change [name=reason]").fill("Delivery " + amount)
        tab.locator("#change [name=amount]").fill(amount)
        tab.locator("#change button").click()
        expect(tab.locator("#details")).not_to_be_visible()
        tab.locator("tbody tr").first.click()
    expect(tab.locator("#activity")).to_contain_text("Delivery 15")
    tab.locator("#change [name=action]").select_option("resolve")
    tab.locator("#change [name=target]").select_option(index=1)
    tab.locator("#change button").click()
    expect(tab.locator("#details")).not_to_be_visible()
    tab.locator("tbody tr").first.click()
    expect(tab.locator("#details .dispute-note")).to_contain_text("₹15.00")
    tab.locator("#details .close").click()
    tab.locator(".prompt input").fill("What is pending for Bright Works?")
    tab.locator(".prompt .ask button[type=submit]").click()
    expect(tab.locator(".message").last).to_contain_text("2,329.85")
    url = tab.locator(".message a").first.get_attribute("href")
    print("chat answer", tab.locator(".message").last.inner_text())
    other = visit()
    assert other.request.get(origin + url).status == 404
    other.locator("#search").fill("Bright Works")
    expect(other.locator(".empty")).to_be_visible()
    print("isolation OK")
    for section in [
        "receivable",
        "payable",
        "due",
        "disputes",
        "recurring",
        "future",
        "imports",
        "reports",
        "billing",
    ]:
        tab.locator('nav [href="?section=' + section + '"]').click()
        if section == "reports":
            buttons = tab.locator("[data-report]")
            expect(buttons).to_have_count(8)
            for index in [0, 1]:
                year = tab.locator("#year").select_option(index=index)[0]
                for button in buttons.all():
                    with tab.expect_download() as d:
                        button.click()
                    file = d.value
                    assert year in file.suggested_filename
                    if button.get_attribute("data-format") == "csv":
                        with file.path().open(encoding="utf-8-sig") as stream:
                            rows = csv.DictReader(stream)
                            assert "Debit" in rows.fieldnames and "Credit" in rows.fieldnames
                            if index == 0 and button.get_attribute("data-report") == "journal":
                                assert any(
                                    row["Reference"] == "INV-8801"
                                    and row["Time"]
                                    and row["Debit"] == "250.15"
                                    for row in rows
                                )
                    else:
                        assert file.path().read_bytes().startswith(b"%PDF")
        elif section == "imports":
            expect(tab.locator("#jobs article")).to_have_count(5)
        elif section != "billing":
            if section == "future":
                expect(tab.locator(".empty")).to_be_visible()
            else:
                expect(tab.locator("tbody tr").first).to_be_visible()
            check_mobile_table(tab)
            if section in ("due", "recurring"):
                expect(tab.locator("td.amount small").first).to_be_visible()
            tab.set_viewport_size(desktop)
            expect(tab.locator("#ledger thead th:visible")).to_have_count(7)
        print(section, "OK")
    other.set_viewport_size({"width": 390, "height": 844})
    other.wait_for_timeout(400)
    assert other.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    for session in (tab, other):
        session.locator(".exit").click()
        expect(session.locator("#user")).to_be_visible()
    print(errors)
    assert not errors
    browser.close()
