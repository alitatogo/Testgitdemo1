"""
从球探体育页面提取所有数据表格，汇总到一个 CSV 文件。
用法:
  1. 先通过浏览器 MCP 工具获取页面 HTML，保存到 page.html
  2. python scrape_tables.py
"""

import csv
import json
import re
import sys
from pathlib import Path

from bs4 import BeautifulSoup

# ── 配置 ──────────────────────────────────────────────
HTML_FILE = Path(__file__).parent / "page.html"
CSV_FILE = Path(__file__).parent / "output.csv"
TABLE_SEPARATOR = ""  # 表格之间的空行


def unescape_cached_html(cache_path: str) -> str:
    """将 MCP 缓存文件中的 JSON-escaped HTML 还原为原始 HTML。"""
    raw = Path(cache_path).read_text(encoding="utf-8")
    # 找到 ```json 和 ``` 之间的内容
    m = re.search(r'```json\n(.*)\n```', raw, re.DOTALL)
    if m:
        return json.loads(m.group(1))
    # fallback: 直接返回
    return raw


def safe_int(val, default=1):
    """安全转换为 int。"""
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def get_attr(tag, name, default=None):
    """安全获取标签属性（兼容 attrs 为 None 的情况）。"""
    if tag.attrs is None:
        return default
    return tag.attrs.get(name, default)


def extract_cell_text(td) -> str:
    """提取单元格的干净文本。"""
    # 移除隐藏元素
    for hidden in td.find_all(style=re.compile(r"display\s*:\s*none")):
        hidden.decompose()
    text = td.get_text(separator=" ", strip=True)
    # 清理多余空白
    return re.sub(r"\s+", " ", text).strip()


def table_to_rows(table) -> list[list[str]]:
    """将一个 <table> 转换为二维字符串列表。
    策略：提取每行单元格文本，过滤掉「容器行」（首格超长文本），
    保证输出干净可读。
    """
    all_rows = table.find_all("tr")
    if not all_rows:
        return []

    raw_rows = []
    for tr in all_rows:
        cells = tr.find_all(["td", "th"])
        row = [extract_cell_text(c) for c in cells]
        if any(cell.strip() for cell in row):  # 跳过全空行
            raw_rows.append(row)

    if not raw_rows:
        return []

    # 过滤「容器行」：首格文本 > 50 字符 → 说明是跨子表格的大杂烩
    filtered = [r for r in raw_rows if len(r[0]) <= 50]

    # 如果过滤后所剩无几，说明判断有误，回退到原始数据
    if len(filtered) < len(raw_rows) * 0.3:
        filtered = raw_rows

    return filtered


def get_table_label(table, index: int) -> str:
    """为表格生成一个可读的标签。"""
    tid = get_attr(table, "id", "")
    if tid:
        # 将已知 ID 映射为中文标签
        label_map = {
            "oddsTable": "赔率对比",
            "analy_BetfaStandard": "必发标盘",
            "analy_BetfaTotal": "必发进球数",
            "table_referee": "裁判数据",
            "table_com": "数据对比",
            "table_v": "对赛往绩",
            "table_hn": "主队近期战绩",
            "table_an": "客队近期战绩",
            "vsOld": "历史交锋走势(旧)",
            "vsNew": "历史交锋走势",
            "TeamPk_letGoal_h": "相同亚让(主)",
            "TeamPk_totalScore_h": "相同进球数(主)",
            "TeamPk_letGoal_g": "相同亚让(客)",
            "TeamPk_totalScore_g": "相同进球数(客)",
        }
        return label_map.get(tid, tid)

    # 尝试从表格前面的兄弟元素获取标题
    prev = table.find_previous_sibling()
    while prev:
        text = prev.get_text(strip=True)
        if text and 2 < len(text) < 30 and not text.startswith("{"):
            return text
        prev = prev.find_previous_sibling()

    # 尝试从第一行第一个单元格获取
    first_row = table.find("tr")
    if first_row:
        first_cell = first_row.find(["td", "th"])
        if first_cell:
            text = extract_cell_text(first_cell)
            if 2 < len(text) < 30:
                return text

    return f"表格_{index}"


def main():
    if not HTML_FILE.exists():
        print(f"错误: 找不到 {HTML_FILE}")
        print("请先运行以下步骤获取页面 HTML:")
        print("  1. 用浏览器 MCP 工具 navigate_page 到目标 URL")
        print("  2. 用 evaluate_script 提取 document.documentElement.outerHTML")
        print("  3. 将结果保存到 page.html")
        sys.exit(1)

    html = HTML_FILE.read_text(encoding="utf-8")
    soup = BeautifulSoup(html, "lxml")

    # 找到所有表格，排除嵌套在其他表格内的子表格
    all_tables = soup.find_all("table")
    nested = set()
    for t in all_tables:
        for child in t.find_all("table"):
            if child is not t:
                nested.add(id(child))
    tables = [t for t in all_tables if id(t) not in nested]
    print(f"页面共 {len(all_tables)} 个 <table>，排除嵌套后剩 {len(tables)} 个")

    # 过滤出有意义的表格（至少 2 行，且有实际文本内容）
    meaningful_tables = []
    seen_text = set()  # 去重
    for i, t in enumerate(tables):
        rows = t.find_all("tr")
        text = t.get_text(strip=True)
        if len(rows) < 2 or len(text) <= 10:
            continue
        # 用前 200 字符去重
        sig = text[:200]
        if sig in seen_text:
            continue
        seen_text.add(sig)
        meaningful_tables.append((i, t))

    print(f"其中有 {len(meaningful_tables)} 个有意义的数据表格")

    # 写入 CSV
    with open(CSV_FILE, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        total_rows = 0
        table_count = 0

        for idx, (orig_i, table) in enumerate(meaningful_tables):
            label = get_table_label(table, orig_i)
            rows = table_to_rows(table)

            if not rows:
                continue

            # 表格标题前空一行（与上一个表格分隔）
            if table_count > 0:
                writer.writerow([])
                total_rows += 1

            # 写表格标题行
            writer.writerow([f"── {label} ──"])
            total_rows += 1

            # 写数据行
            for row in rows:
                if any(cell.strip() for cell in row):
                    writer.writerow(row)
                    total_rows += 1

            # 表格标题后空一行
            writer.writerow([])
            total_rows += 1
            table_count += 1

    print(f"\n已写入 {CSV_FILE}")
    print(f"共 {total_rows} 行")


if __name__ == "__main__":
    main()
