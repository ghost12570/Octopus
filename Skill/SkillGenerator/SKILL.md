# SkillGenerator 技能

交互式生成符合 Octopus 规范的 Skill 包（SKILL.md + Python 脚本 + 子文档），并自动注册到路由表。
通过大模型将自然语言需求转化为结构化的技能包，免去手动编写模板文件的繁琐过程。

## 可用工具
- `skill_generator.py` -- 主入口脚本，交互式收集需求信息，调用大模型生成 Skill 包并写入磁盘。
- `llm_client.py` -- 大模型 API 调用封装，复用项目 config.json 配置，兼容 OpenAI 接口。
- `prompts.py` -- Prompt 模板构建与 JSON 提取，把用户输入组装成结构化的生成指令。
- `generator.py` -- 文件生成器，解析 LLM 返回的 JSON，创建文件夹、写入文件、注册路由。

## 使用流程
1. 执行 `python Skill/SkillGenerator/skill_generator.py` 启动交互式生成器。
2. 生成器自动检查 config.json 中的模型配置（API Key / Base URL / ModelID）。
3. 逐步输入 8 项需求信息：Skill 名称、描述、所需输入、参考资料、产物示例、产物要求、是否需要脚本、额外说明。
4. 预览收集的信息，确认后调用大模型生成 Skill 包。
5. 预览生成结果（SKILL.md 内容、脚本名、子文档列表），确认后写入磁盘。
6. 自动在 `skill_router.yaml` 追加注册新 Skill 的 path 与触发关键词。

## 生成器产物结构
```
Skill/{SkillName}/
├── SKILL.md              # 主说明文件（必须，短小精悍）
├── {skill_name}.py       # 可选，完整可运行的 Python 脚本
└── {sub_doc}.md          # 可选，详尽内容下沉到子文档
```

## 脚本用法
```bash
# 交互式生成（推荐）
python Skill/SkillGenerator/skill_generator.py

# 在 Octopus 会话中通过 python_exec 工具调用
# python_exec(code="import subprocess; subprocess.run(['python', 'Skill/SkillGenerator/skill_generator.py'], cwd='<项目根>')")
```

## 模块说明
| 文件 | 职责 |
|------|------|
| `skill_generator.py` | 主入口，交互式收集 + 流程编排 |
| `llm_client.py` | 读 config.json 模型配置，封装 OpenAI 单轮调用 |
| `prompts.py` | System/User Prompt 模板 + JSON 提取容错 |
| `generator.py` | JSON 校验 + 创建文件夹 + 写文件 + 注册路由 |

## 注意事项
- 生成器复用 `config/config.json` 中的模型配置，无需单独配置 API Key。
- 如果 config.json 不可用，启动时支持手动输入 API 配置。
- 生成的 SKILL.md 遵循项目规范：150 行以内、只写全局视图、详尽内容下沉子文档。
- 路由注册采用追加模式，不会覆盖已有配置；注册后需重启 Octopus 使路由生效。
- 大模型返回 JSON 时可能带 markdown 代码块包裹，`extract_json_from_response()` 会自动清理。
- 同名 Skill 文件夹已存在时会拒绝覆盖，需手动删除后重试。

## 详细参考
- Skill 开发规范见 [SKILL_DEV_GUIDE.md](../SKILL_DEV_GUIDE.md)
- 路由配置说明见 [skill_router.yaml](../Router/skill_router.yaml)