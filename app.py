import threading
import time
from datetime import datetime
import tkinter as tk
from tkinter import ttk, messagebox

from selenium import webdriver
from selenium.common.exceptions import TimeoutException
from selenium.webdriver.common.by import By
from selenium.webdriver.edge.options import Options as EdgeOptions
from selenium.webdriver.support.ui import WebDriverWait


APP_TITLE = "问卷自动填写器（Windows）"
APP_GEOMETRY = "700x620"


def log_text(widget, text):
    widget.configure(state="normal")
    widget.insert("end", text + "\n")
    widget.see("end")
    widget.configure(state="disabled")


def js_set_value(driver, element, value):
    driver.execute_script("""
        const el = arguments[0];
        const value = arguments[1];
        el.focus();

        try { el.removeAttribute('readonly'); } catch(e) {}
        try { el.removeAttribute('disabled'); } catch(e) {}

        const proto = Object.getPrototypeOf(el);
        const desc = Object.getOwnPropertyDescriptor(proto, 'value');
        if (desc && desc.set) {
            desc.set.call(el, value);
        } else {
            el.value = value;
        }

        el.dispatchEvent(new Event('input', { bubbles: true }));
        el.dispatchEvent(new Event('change', { bubbles: true }));
        el.dispatchEvent(new KeyboardEvent('keyup', { bubbles: true, key: 'Enter' }));
        el.blur();
    """, element, value)


def get_rect(driver, el):
    return driver.execute_script("""
        const r = arguments[0].getBoundingClientRect();
        return {
            left: r.left, top: r.top, right: r.right, bottom: r.bottom,
            width: r.width, height: r.height
        };
    """, el)


def is_real_editable_input(driver, el):
    try:
        if not el.is_displayed():
            return False

        tag = el.tag_name.lower()
        if tag not in ["input", "textarea"]:
            return False

        t = (el.get_attribute("type") or "").lower()
        if t in ["hidden", "file", "checkbox", "radio", "button", "submit", "reset", "image"]:
            return False

        readonly = el.get_attribute("readonly")
        disabled = el.get_attribute("disabled")
        if readonly is not None or disabled is not None:
            return False

        rect = get_rect(driver, el)
        if rect["width"] < 80 or rect["height"] < 20:
            return False

        return True
    except Exception:
        return False


def get_visible_inputs(driver):
    els = driver.find_elements(By.CSS_SELECTOR, "input, textarea")
    out = []
    for el in els:
        if is_real_editable_input(driver, el):
            out.append(el)
    return out


def score_input_for_label(driver, label_rect, input_el):
    rect = get_rect(driver, input_el)
    vertical_gap = rect["top"] - label_rect["bottom"]
    horizontal_offset = abs(rect["left"] - label_rect["left"])

    if rect["bottom"] < label_rect["top"] - 5:
        return None
    if vertical_gap > 220:
        return None

    penalty = 0
    if vertical_gap < -10:
        penalty += 80

    return abs(vertical_gap) * 3 + horizontal_offset + penalty


def get_label_candidates(driver, label_text):
    xpath_patterns = [
        f"//*[normalize-space(text())='{label_text}']",
        f"//*[contains(normalize-space(text()), '{label_text}')]",
    ]

    nodes = []
    seen = set()
    for xp in xpath_patterns:
        try:
            for el in driver.find_elements(By.XPATH, xp):
                try:
                    if not el.is_displayed():
                        continue
                    key = el.id
                    if key in seen:
                        continue
                    txt = (el.text or "").strip()
                    if label_text not in txt:
                        continue
                    seen.add(key)
                    nodes.append(el)
                except Exception:
                    pass
        except Exception:
            pass
    return nodes


def find_input_by_label(driver, label_text, used_input_ids):
    label_nodes = get_label_candidates(driver, label_text)
    inputs = get_visible_inputs(driver)

    best = None
    best_score = None

    for label in label_nodes:
        try:
            label_rect = get_rect(driver, label)
            if label_rect["top"] < 80:
                continue

            for inp in inputs:
                try:
                    if inp.id in used_input_ids:
                        continue

                    score = score_input_for_label(driver, label_rect, inp)
                    if score is None:
                        continue

                    inp_rect = get_rect(driver, inp)
                    if inp_rect["width"] < 150:
                        continue

                    if best_score is None or score < best_score:
                        best_score = score
                        best = inp
                except Exception:
                    pass
        except Exception:
            pass

    return best


def robust_fill(driver, element, value):
    try:
        driver.execute_script("arguments[0].scrollIntoView({block:'center'});", element)
        time.sleep(0.15)
        element.click()
        time.sleep(0.1)
        try:
            element.clear()
        except Exception:
            pass
        element.send_keys(value)
        current = (element.get_attribute("value") or "").strip()
        if current == value.strip():
            return True, "send_keys 成功"
    except Exception:
        pass

    try:
        driver.execute_script("arguments[0].scrollIntoView({block:'center'});", element)
        time.sleep(0.1)
        js_set_value(driver, element, value)
        current = (element.get_attribute("value") or "").strip()
        if current == value.strip():
            return True, "JS 赋值成功"
    except Exception:
        pass

    return False, "写入失败"


def try_submit(driver):
    selectors = [
        (By.XPATH, "//*[contains(text(),'提交')]"),
        (By.XPATH, "//*[contains(text(),'完成')]"),
        (By.XPATH, "//*[contains(text(),'确认')]"),
        (By.CSS_SELECTOR, "button"),
        (By.CSS_SELECTOR, "div[role='button']"),
        (By.CSS_SELECTOR, "input[type='submit']"),
    ]
    for by, selector in selectors:
        try:
            elements = driver.find_elements(by, selector)
            for btn in elements:
                txt = (btn.text or btn.get_attribute("value") or "").strip()
                if selector in ["button", "div[role='button']"]:
                    if not any(k in txt for k in ["提交", "完成", "确认"]):
                        continue
                if btn.is_displayed():
                    driver.execute_script("arguments[0].scrollIntoView({block:'center'});", btn)
                    time.sleep(0.15)
                    try:
                        btn.click()
                    except Exception:
                        driver.execute_script("arguments[0].click();", btn)
                    return True
        except Exception:
            pass
    return False


def parse_schedule_time(text):
    text = (text or "").strip()
    if not text:
        return None

    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            pass

    raise ValueError("定时开始时间格式错误，请使用 YYYY-MM-DD HH:MM 或 YYYY-MM-DD HH:MM:SS")


def wait_until_publish(start_dt, driver, status_widget, stop_flag):
    if start_dt is None:
        return

    log_text(status_widget, f"已启用定时模式，计划开始时间：{start_dt.strftime('%Y-%m-%d %H:%M:%S')}")

    while not stop_flag["stop"]:
        now = datetime.now()
        seconds_left = (start_dt - now).total_seconds()
        if seconds_left <= 0:
            log_text(status_widget, "已到开始时间，立即执行填写。")
            break

        if seconds_left > 60:
            log_text(status_widget, f"距离开始还有 {int(seconds_left)} 秒，程序将保持页面打开。")
            time.sleep(30)
        elif seconds_left > 10:
            log_text(status_widget, f"距离开始还有 {int(seconds_left)} 秒。")
            time.sleep(5)
        elif seconds_left > 3:
            log_text(status_widget, f"距离开始还有 {seconds_left:.1f} 秒。")
            time.sleep(1)
        else:
            while (start_dt - datetime.now()).total_seconds() > 0:
                time.sleep(0.05)
            break

    if stop_flag["stop"]:
        raise RuntimeError("任务已取消。")

    try:
        driver.refresh()
        time.sleep(1.2)
    except Exception:
        pass


def fill_fields(driver, status_widget, name, college, student_id, contact):
    all_inputs = get_visible_inputs(driver)
    log_text(status_widget, f"检测到可用输入框数量：{len(all_inputs)}")

    field_map = [
        ("姓名", name),
        ("学院", college),
        ("学号", student_id),
        ("手机号", contact),
    ]

    used_input_ids = set()
    found_count = 0

    for label_text, value in field_map:
        candidates = [label_text]
        if label_text == "手机号":
            candidates = ["手机号", "联系方式"]

        el = None
        used_label = None
        for lab in candidates:
            el = find_input_by_label(driver, lab, used_input_ids)
            if el:
                used_label = lab
                break

        if el:
            found_count += 1
            used_input_ids.add(el.id)
            ok, msg = robust_fill(driver, el, value)
            if ok:
                log_text(status_widget, f"{label_text} 填写成功（匹配标签：{used_label}）：{msg}")
            else:
                log_text(status_widget, f"{label_text} 填写失败（匹配标签：{used_label}）：{msg}")
        else:
            log_text(status_widget, f"未找到字段：{label_text}")

    log_text(status_widget, f"按标签匹配到字段数量：{found_count}")


def fill_form(url, name, college, student_id, contact, auto_submit, schedule_text, status_widget, run_button, stop_flag):
    driver = None
    try:
        if not url.strip():
            raise ValueError("请先输入问卷地址。")

        start_dt = parse_schedule_time(schedule_text)

        log_text(status_widget, "正在启动 Edge 浏览器...")
        options = EdgeOptions()
        options.add_argument("--start-maximized")
        options.add_argument("--disable-blink-features=AutomationControlled")

        driver = webdriver.Edge(options=options)
        wait = WebDriverWait(driver, 25)

        log_text(status_widget, f"正在打开：{url}")
        driver.get(url)

        time.sleep(3)

        try:
            wait.until(lambda d: len(d.find_elements(By.CSS_SELECTOR, "input, textarea")) >= 1)
        except TimeoutException:
            pass

        if start_dt is not None:
            log_text(status_widget, "定时模式下，浏览器将保持打开，便于维持登录状态。")
            wait_until_publish(start_dt, driver, status_widget, stop_flag)

        fill_fields(driver, status_widget, name, college, student_id, contact)

        if auto_submit:
            log_text(status_widget, "正在尝试自动提交...")
            ok = try_submit(driver)
            if ok:
                log_text(status_widget, "已尝试点击提交按钮。")
            else:
                log_text(status_widget, "未找到可点击的提交按钮，请手动检查页面。")
        else:
            log_text(status_widget, "未勾选“自动提交”，请手动确认后再提交。")

        log_text(status_widget, "任务完成。浏览器会保持打开，方便你检查结果。")
        messagebox.showinfo("完成", "填写完成，请查看浏览器中的结果。")

    except Exception as e:
        messagebox.showerror("运行失败", str(e))
        log_text(status_widget, f"错误：{e}")
    finally:
        run_button.config(state="normal")


def start_task(url_var, name_var, college_var, sid_var, contact_var, auto_submit_var, schedule_var, status_widget, run_button, stop_flag):
    run_button.config(state="disabled")
    stop_flag["stop"] = False
    status_widget.configure(state="normal")
    status_widget.delete("1.0", "end")
    status_widget.configure(state="disabled")

    thread = threading.Thread(
        target=fill_form,
        args=(
            url_var.get(),
            name_var.get(),
            college_var.get(),
            sid_var.get(),
            contact_var.get(),
            auto_submit_var.get(),
            schedule_var.get(),
            status_widget,
            run_button,
            stop_flag,
        ),
        daemon=True
    )
    thread.start()


def stop_task(stop_flag, status_widget):
    stop_flag["stop"] = True
    log_text(status_widget, "已请求取消任务。")


def fill_now_template(schedule_var):
    now = datetime.now()
    schedule_var.set(now.strftime("%Y-%m-%d %H:%M:%S"))


def main():
    root = tk.Tk()
    root.title(APP_TITLE)
    root.geometry(APP_GEOMETRY)
    root.resizable(False, False)

    pad = {"padx": 12, "pady": 6}

    url_var = tk.StringVar()
    name_var = tk.StringVar()
    college_var = tk.StringVar()
    sid_var = tk.StringVar()
    contact_var = tk.StringVar()
    schedule_var = tk.StringVar()
    auto_submit_var = tk.BooleanVar(value=False)
    stop_flag = {"stop": False}

    ttk.Label(root, text="问卷地址").grid(row=0, column=0, sticky="w", **pad)
    ttk.Entry(root, textvariable=url_var, width=68).grid(row=0, column=1, columnspan=3, **pad)

    ttk.Label(root, text="姓名").grid(row=1, column=0, sticky="w", **pad)
    ttk.Entry(root, textvariable=name_var, width=68).grid(row=1, column=1, columnspan=3, **pad)

    ttk.Label(root, text="学院").grid(row=2, column=0, sticky="w", **pad)
    ttk.Entry(root, textvariable=college_var, width=68).grid(row=2, column=1, columnspan=3, **pad)

    ttk.Label(root, text="学号").grid(row=3, column=0, sticky="w", **pad)
    ttk.Entry(root, textvariable=sid_var, width=68).grid(row=3, column=1, columnspan=3, **pad)

    ttk.Label(root, text="联系方式/手机号").grid(row=4, column=0, sticky="w", **pad)
    ttk.Entry(root, textvariable=contact_var, width=68).grid(row=4, column=1, columnspan=3, **pad)

    ttk.Label(root, text="定时开始时间").grid(row=5, column=0, sticky="w", **pad)
    ttk.Entry(root, textvariable=schedule_var, width=38).grid(row=5, column=1, sticky="w", **pad)
    ttk.Button(root, text="填入当前时间", command=lambda: fill_now_template(schedule_var)).grid(row=5, column=2, sticky="w", **pad)
    ttk.Label(root, text="格式：YYYY-MM-DD HH:MM[:SS]").grid(row=5, column=3, sticky="w", **pad)

    ttk.Checkbutton(root, text="自动提交", variable=auto_submit_var).grid(row=6, column=1, sticky="w", **pad)

    status_widget = tk.Text(root, width=82, height=18, state="disabled")

    run_button = ttk.Button(
        root,
        text="开始填写",
        command=lambda: start_task(
            url_var, name_var, college_var, sid_var, contact_var,
            auto_submit_var, schedule_var, status_widget, run_button, stop_flag
        )
    )
    run_button.grid(row=7, column=1, sticky="w", **pad)

    ttk.Button(root, text="取消等待", command=lambda: stop_task(stop_flag, status_widget)).grid(row=7, column=2, sticky="w", **pad)

    ttk.Label(root, text="运行日志").grid(row=8, column=0, sticky="nw", **pad)
    status_widget.grid(row=8, column=1, columnspan=3, **pad)

    tip = (
        "说明：\n"
        "1. 定时开始时间留空时，立即填写。\n"
        "2. 若填写了定时时间，程序会先打开页面并保持登录，到点后立即刷新并填写。\n"
        "3. 为减少时间误差，开始前几秒会进入高频等待。\n"
        "4. 仅用于你自己创建或已获授权测试的问卷。"
    )
    ttk.Label(root, text=tip, foreground="#666").grid(row=9, column=1, columnspan=3, sticky="w", padx=12, pady=(0, 8))

    root.mainloop()


if __name__ == "__main__":
    main()
