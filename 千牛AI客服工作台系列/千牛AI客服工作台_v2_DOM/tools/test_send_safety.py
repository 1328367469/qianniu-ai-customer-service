# -*- coding: utf-8 -*-
"""发送安全回归测试：绝不能「没发出去就切走/关掉会话」。

背景（2026-09-24 13:33~13:34 线上事故，已用真实截图取证）：
  1) 发送成功判定极性写反：拿「粘贴后」当基线判「无变化=输入框已清空」，
     导致点了没反应也会误报「已发送」；
  2) 切换客户时千牛弹出「你还未回复该消费者或者还有草稿未发送，确认仍要
     关闭会话吗？」二次确认框，弹窗遮罩+抢焦点，之后所有粘贴/点击失效；
  3) 该弹窗居中、与聊天区中部重叠，被「聊天区有变化=已发送」误判成发送成功。

本测试断言：
  A) 发送按钮定位/校验：蓝底「发送」通过，白底「关闭」被拒（真实截图 + 合成图）；
  B) 弹窗检测：真实事故截图能检出弹窗，无弹窗界面不误报；
  C) 发送成功判定：弹窗造成的中部变化不算已发送，底部新增消息才算；
  D) 合成界面下端到端：定位到的坐标必须是发送按钮，不能是关闭按钮。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))

from PIL import Image, ImageDraw  # noqa: E402
from locator import (find_send_button, verify_send_button, button_pixel_score,  # noqa: E402
                     detect_modal_dialog)
from monitor import is_bottom_change  # noqa: E402

FAILED = []
REAL_SHOT = r"C:\Users\a\.workbuddy\clipboard-images\clipboard-2026-09-24T05-34-46-879Z-70d081ad.png"


def check(name, got, want):
    ok = (got == want)
    print(f"{'PASS' if ok else 'FAIL'} | {name}: got={got} want={want}")
    if not ok:
        FAILED.append(name)


# ===================== A) 真实事故截图取证 =====================
print("---- A) 真实事故截图 1638x1200 ----")
if os.path.exists(REAL_SHOT):
    real = Image.open(REAL_SHOT).convert("RGB")
    rect = (0, 0, real.size[0], real.size[1])
    SEND_REAL = (968, 1166)     # 实测蓝色按钮 bbox x928-1008 y1152-1180
    CLOSE_REAL = (873, 1166)    # 实测白色按钮 bbox x834-913

    sb = find_send_button(real, rect)
    print("  像素法定位:", sb, " 真实发送按钮:", SEND_REAL)
    check("真实截图定位到发送按钮(±40px)",
          abs(sb[0] - SEND_REAL[0]) <= 40 and abs(sb[1] - SEND_REAL[1]) <= 40, True)

    s_s, s_c = button_pixel_score(real, SEND_REAL), button_pixel_score(real, CLOSE_REAL)
    print(f"  发送按钮彩色占比={s_s:.2f}  关闭按钮彩色占比={s_c:.2f}")
    check("真实:发送按钮通过校验", verify_send_button(real, SEND_REAL), True)
    check("真实:关闭按钮被拒绝", verify_send_button(real, CLOSE_REAL), False)

    box = detect_modal_dialog(real, rect)
    print("  弹窗检测:", box)
    check("真实:检出居中确认弹窗", box is not None, True)
else:
    print("  (跳过：未找到事故截图)")

# ===================== B) 合成界面（无弹窗）不得误报 =====================
print("---- B) 合成正常界面 ----")


def build_window(with_modal=False, W=1638, H=1200):
    """按真实布局合成：顶部蓝色页签(干扰)、中部聊天区、底部「关闭(白)/发送(蓝)」。"""
    img = Image.new("RGB", (W, H), (255, 255, 255))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W, 60], fill=(245, 246, 248))
    d.rectangle([20, 15, 120, 45], fill=(19, 114, 229))      # 顶部蓝色页签（干扰）
    d.rectangle([0, H - 390, W, H - 340], fill=(240, 241, 243))  # 工具栏
    d.rectangle([0, H - 100, W, H], fill=(245, 246, 248))        # 底部按钮行
    d.rectangle([760, H - 50, 800, H - 20], fill=(19, 114, 229))  # 左侧蓝色图标（干扰）
    d.rectangle([834, H - 50, 913, H - 20], fill=(255, 255, 255), outline=(200, 200, 200))  # 关闭
    d.text((855, H - 38), "关闭", fill=(120, 120, 120))
    d.rectangle([928, H - 50, 1008, H - 20], fill=(19, 114, 229))  # 发送
    if with_modal:  # 居中确认弹窗（按真实取证：宽蓝色头部横条 + 纯白面板 + 底部按钮）
        d.rectangle([705, 445, 1216, 700], fill=(255, 255, 255), outline=(214, 214, 214))
        d.rectangle([705, 445, 1216, 490], fill=(61, 127, 255))     # 蓝色头部横条
        d.rectangle([760, 600, 900, 650], fill=(61, 127, 255))      # 蓝色「关闭」按钮
        d.rectangle([930, 600, 1070, 650], fill=(245, 245, 245), outline=(200, 200, 200))
    return img


normal = build_window(False)
rect = (0, 0, 1638, 1200)
sb = find_send_button(normal, rect)
check("无弹窗界面:定位到发送按钮", abs(sb[0] - 968) <= 40 and abs(sb[1] - 1166) <= 40, True)
check("无弹窗界面:发送通过校验", verify_send_button(normal, (968, 1166)), True)
check("无弹窗界面:关闭被拒绝", verify_send_button(normal, (873, 1166)), False)
check("无弹窗界面:不误报弹窗", detect_modal_dialog(normal, rect) is None, True)

# 最大化界面右侧「智能」栏的蓝色标题不能被误认作发送按钮。
wide = build_window(False, W=1934, H=1046)
dw = ImageDraw.Draw(wide)
dw.rectangle([1445, 70, 1600, 110], fill=(19, 114, 229))  # 右侧栏干扰
dw.rectangle([1355, 1000, 1425, 1030], fill=(19, 114, 229))  # 实际发送
sb_wide = find_send_button(wide, (0, 0, 1934, 1046))
check("最大化右侧栏干扰:仍定位聊天列发送", sb_wide is not None and abs(sb_wide[0] - 1390) <= 40 and abs(sb_wide[1] - 1015) <= 35, True)

modal = build_window(True)
check("合成弹窗界面:检出弹窗", detect_modal_dialog(modal, rect) is not None, True)

# ===================== C) 发送成功判定 =====================
print("---- C) 聊天区变化判定（新消息 vs 居中弹窗）----")
# 聊天区 = layout.json 的 (0.244,0.100,0.635,0.700) → y 120~840，高 720
check("无变化 -> 未发送", is_bottom_change(None, 720), False)
check("底部新增消息 -> 已发送", is_bottom_change((114, 640, 640, 716), 720), True)
# 真实弹窗在聊天区内的相对位置：y 262~498（下缘 498/720=0.69，未触及底部）
check("居中确认弹窗 -> 不算已发送", is_bottom_change((114, 262, 640, 498), 720), False)

print()
if FAILED:
    print(f"结果：{len(FAILED)} 个用例失败 -> {FAILED}")
    sys.exit(1)
print("结果：全部通过")
