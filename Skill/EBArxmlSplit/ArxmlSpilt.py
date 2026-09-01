import xml.etree.ElementTree as ET
import os
import sys

def split_arxml(input_file, output_dir):
    if not os.path.exists(output_dir):
        os.makedirs(output_dir)

    # 使用 iterparse 读取大型 ARXML 文件
    context = ET.iterparse(input_file, events=('start', 'end'))
    context = iter(context)
    event, root = next(context)

    # 找到 AR-PACKAGES
    # 简单的逻辑：提取每个 AR-PACKAGE 并以其中的 SHORT-NAME 命名保存

    # 鉴于文件很大，iterparse 比较合适，但这里简化处理逻辑
    # 我们遍历所有的 AR-PACKAGE 标签

    # 重新解析或使用已有的结构逻辑：由于文件很大，
    # 我们可以手动流式处理标签

    # 使用流式处理
    import sys
    print("Start splitting...")

    with open(input_file, 'r', encoding='utf-8') as f:
        content = f.read()

    # 寻找所有的 AR-PACKAGE 块
    import re
    # 正则提取 AR-PACKAGE
    pattern = re.compile(r'(<AR-PACKAGE>.*?</AR-PACKAGE>)', re.DOTALL)
    packages = pattern.findall(content)

    print(f"Found {len(packages)} AR-PACKAGE blocks")

    for pkg in packages:
        # 获取 SHORT-NAME
        name_match = re.search(r'<SHORT-NAME>(.*?)</SHORT-NAME>', pkg)
        if name_match:
            name = name_match.group(1)
            output_path = os.path.join(output_dir, f"{name}.arxml")

            # 补全头尾
            full_content = f'<?xml version="1.0" encoding="UTF-8"?>\n<AUTOSAR xmlns="http://autosar.org/schema/r4.0">\n  <AR-PACKAGES>\n{pkg}\n  </AR-PACKAGES>\n</AUTOSAR>'

            with open(output_path, 'w', encoding='utf-8') as out:
                out.write(full_content)
            print(f"Generated: {output_path}")

if __name__ == "__main__":
    input_file = r"C:\Users\HYG2SZH\Desktop\My\MyTool\FTAgent\Input\MCAL_Export.arxml"
    output_dir = r"C:\Users\HYG2SZH\Desktop\My\MyTool\FTAgent\Output\Modules"
    split_arxml(input_file, output_dir)