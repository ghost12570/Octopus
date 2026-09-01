---
name: SkillCreator
description: 当用户想要在 Octopus 中新建、开发、优化或添加一个技能（Skill）时触发，协助快速创建符合规范的 Skill。
---

# SkillCreator 技能 🛠️✨

当用户想要在 Octopus 中新建、开发、优化或添加一个技能（Skill）时，本技能会被触发。它可以协助你快速创建符合规范的 Skill！

## 核心任务与流程 🚀
1. **理解需求**：搞清楚用户想要新建的 Skill 的名字（如 `CanDecoder`）和主要功能。
2. **遵守目录规范**：在 `Skill/` 目录下新建一个以 PascalCase 命名的文件夹（如 `Skill/MyAwesomeSkill`）。
3. **创建主文档**：在该文件夹内建立 `SKILL.md` 文件（开头必须包含 YAML Frontmatter，保持在 150 行/6KB 以内，遵循“主文档短小，子文档详尽”的分层设计原则）。
4. **添加必要脚本**：如有需要运行的业务代码，可在该文件夹下放置相关的 `.py` 脚本，并加上清晰的注释。
5. **确保被扫描**：新技能的 `SKILL.md` 开头必须包含 YAML Frontmatter（`name` + `description`），SkillsManager 会自动扫描并更新缓存，无需手动注册路由。
6. **上线自检与测试**：按照自检清单进行检查，并提示用户测试！

## 详细指南 📘
关于更详细的设计原则（主/子文档、Token节省秘诀、常见错误），请**务必阅读并遵循** [SKILL_DEV_GUIDE.md](Skill/SKILL_DEV_GUIDE.md) 🍀