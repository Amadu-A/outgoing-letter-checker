# tests/browser.py
"""Playwright. Полный цикл обычного сотрудника, локальные снимки без рабочих писем."""

import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from app.infra.demo import samples
from app.infra.word import Word


def run(url: str, server: bool = False) -> None:
    """Сравнивает два разрешения, проверяет решения и содержимое скачанной копии."""
    dest = Path(".tmp/browser") / ("server" if server else "local")
    dest.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(locale="ru-RU")
        page.set_default_timeout(60000)
        page.on("pageerror", lambda err: print("Ошибка страницы", str(err)[:150]))
        page.on("dialog", lambda dialog: dialog.accept())
        select = page.locator

        def assets() -> None:
            """Проверяет декодирование иконки и шрифтов кириллицы и латиницы в браузере."""
            assert page.evaluate("""async () => {
                const image = new Image();
                image.src = document.querySelector('link[rel=icon][type="image/svg+xml"]').href;
                await image.decode();
                await document.fonts.ready;
                const faces = await document.fonts.load('600 18px "Open Sans"', 'Письмо № 1');
                return image.naturalWidth === 32 && faces.length === 2 &&
                    getComputedStyle(document.body).fontFamily.includes("Open Sans");
            }""")

        def shots(name: str) -> None:
            """Проверяет границы видимой области и сохраняет локальные PNG."""
            assets()
            for width, height in [(1536, 1024), (1366, 768)]:
                page.set_viewport_size(dict(width=width, height=height))
                page.screenshot(path=dest / f"{name}-{width}.png", animations="disabled")
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth+1"), name
            print(name, flush=True)

        page.goto(url + "/docs")
        expect(select(".opblock")).to_have_count(4, timeout=20000)
        expect(select(".authorize").first).to_be_visible()
        assets()
        expect(select(".opblock-summary-path").first).to_have_css(
            "font-family", '"Roboto Mono", "Letter Symbols", monospace'
        )
        page.goto(url + "/templates")
        select("[data-orgs] button").first.wait_for()
        select("[data-search]").fill("нет_такой_организации")
        expect(select("[data-orgs]")).to_contain_text("Нет эталонов")
        select("[data-search]").fill("")
        select("[data-orgs] button").nth(1).click()
        expect(select("[data-orgs] [aria-current]")).to_have_count(1)
        shots("templates")
        page.get_by_text("История версий", exact=True).click()
        expect(select(".versions button").first).to_be_visible()
        page.goto(url + "/")
        docs = samples()
        select("[data-input]").set_input_files(
            [
                {"name": n, "mimeType": "application/octet-stream", "buffer": docs[n]}
                for n in ("Письмо.docx", "Спецификация.pdf", "Чистое.docx")
            ]
        )
        select("[data-list] button").last.click()
        expect(select("[data-start]")).to_have_text("Проверить 2 файла")
        page.get_by_text("Реквизиты карточки", exact=True).click()
        select("[name=addressee]").fill("Образцов И. С.")
        page.get_by_text("Реквизиты карточки", exact=True).click()
        if server:
            # При отсутствии учебного каталога на сервере сотрудник явно задаёт сравнение.
            if not select("[name=organization] option").filter(has_text="Учебный маяк").count():
                catalog = page.request.get(url + "/ui-api/v1/templates").json()
                vid = next(v["id"] for v in catalog["versions"] if v["code"] == "НТ" and v["active"])
                select("[name=organization]").select_option(value=vid)
        shots("upload")
        select("[data-start]").click()
        page.wait_for_url("**/checks/*")
        print("check", page.url.rsplit("/", 1)[1], flush=True)
        select(".sheet img").first.wait_for(timeout=180000)
        expect(select(".sheet img").first).not_to_have_js_property("naturalWidth", 0)
        expect(select("[data-side=after]")).to_have_attribute("aria-pressed", "true")
        # У отступа, кегля и гарнитуры одного абзаца должны быть отдельные зоны наведения.
        markers = select(".sheet .mark--line")
        markers.first.wait_for()
        positions = markers.evaluate_all(
            "items => items.map(b => [b.style.left,b.style.top].join('/'))"
        )
        assert len(set(positions)) == len(positions) and len(positions) >= 3
        shots("results")
        markers.first.click()
        expect(select("article.is-current")).to_be_visible()
        page.mouse.move(0, 0)
        select(".review__issues").evaluate("panel => panel.scrollTop = 0")
        select(".sheets").evaluate("panel => panel.scrollTop = 0")
        select("[data-more]").click()
        expect(select("[data-zoom]")).to_have_text("110%")
        select("[data-less]").click()
        select("[data-side=before]").click()
        select(".mark").first.wait_for()
        select(".sheets").hover()
        page.mouse.wheel(0, 400)
        expect(select(".sheets")).not_to_have_js_property("scrollTop", 0)
        select("[data-side=after]").click()
        indent = select("article").filter(has_text="Первая строка").first
        expect(indent).to_be_visible()
        indent.locator("[data-action=rejected]").click()
        expect(indent.locator("[data-action=rejected]")).to_have_attribute("aria-pressed", "true")
        indent.locator("[data-action=accepted]").click()
        expect(indent.locator("[data-action=accepted]")).to_have_attribute("aria-pressed", "true")
        typo = select("article").filter(has_text="соответсвии").first
        if not server or typo.count():
            typo.locator("[data-action=deleted]").click()
            expect(typo).to_have_count(0)
        select("[data-file]").click()
        select("[data-menu] button").nth(1).click()
        expect(select("[data-file]")).to_contain_text("Спецификация")
        select("[data-file]").click()
        select("[data-menu] button").first.click()
        expect(select("[data-save]")).to_be_enabled(timeout=180000)
        select("[data-save]").click()
        with page.expect_download(timeout=180000) as download:
            select("[data-downloads] a").first.click(timeout=180000)
        target = dest / "checked.docx"
        download.value.save_as(target)
        word = Word(target.read_bytes(), 200 * 1024**2)
        text = "\n".join(b["text"] for b in word.blocks)
        assert all(t in text for t in ("соответсвии", "50 000", "01.02.2026", "Образцову И. П."))
        assert next(b for b in word.blocks if "Направляем" in b["text"])["fmt"]["first"] == 425
        page.goto(url + "/history")
        select("[data-rows] tr").first.wait_for()
        shots("history")
        select("[name=query]").fill("Письмо")
        select("[data-rows] a").first.click()
        select("[data-summary] summary").click()
        expect(select("[data-log]")).to_contain_text("Журнал")
        browser.close()
        print("Браузер и DOCX проверены")


if __name__ == "__main__":
    run(sys.argv[1], "server" in sys.argv)
