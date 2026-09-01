import json
import os
import re
import sys
import argparse
from datetime import datetime

PrjCfgKeyList = ["T1J", "A2", "A3", "A4", "A5", "A6", "A7", "A8", "A9", "A10", "B", "3DZA"]

# 项目 → 构建目录名前缀映射
PROJECT_PREFIX_MAP = {
    "T1J": "Build_SERES_CDC_",
    "A2":  "Build_SERES_CDC_",
    "A3":  "Build_SERES_CDC_",
    "A4":  "Build_SERES_CDC_",
    "A5":  "Build_SERES_CDC_",
    "A6":  "Build_SERES_CDC_",
    "A7":  "Build_SERES_CDC_",
    "A8":  "Build_SERES_CDC_",
    "A9":  "Build_SERES_CDC_",
    "A10": "Build_SERES_CDC_",
    "B":   "Build_SERES_CDC_",
    "3DZA":"Build_GHAC_IDC_",
}
# True: 使用 AI 分类; False: 使用固定规则分类
USE_AI_CLASSIFY = True
# True: 使用精简 prompt（推荐本地 LLM）; False: 加载完整 ClassifierSkill.md
AI_USE_COMPACT_PROMPT = True
# 每批 AI 分类文件数（本地 LLM 易啰嗦，分批可避免 finish_reason=length）；0=不分批
AI_BATCH_SIZE = 500
# 本地 Qwen 等模型：禁用 thinking，避免占满 max_tokens
AI_DISABLE_THINKING = True
# 批次结果不足时自动拆半重试
AI_RETRY_SPLIT = True
# True: 弹窗选 compile_commands.json; False: 自动查找
SELECT_COMPILE_COMMANDS_BY_DIALOG = False
AI_CONFIG_FILENAME = "ai_config.json"
SKILL_MD_FILENAME = "ClassifierSkill.md"

# 紧凑分类协议：单字符类别码，输出 token 最小化
CATEGORY_CODE_TO_NAME = {
    's': 'BSW static Code',
    'b': 'BSW config Code',
    'm': 'MCAL static code',
    'g': 'MCAL Cfg code',
    'a': 'APP code',
    'h': 'HSM',
    'o': 'Other',
}
CATEGORY_NAME_TO_CODE = {v: k for k, v in CATEGORY_CODE_TO_NAME.items()}

COMPACT_PROTOCOL_INSTRUCTIONS = """\
OUTPUT RULES (mandatory):
- Reply with ONLY lines: <id>:<cat>[:<sec>]
- First character of your reply MUST be a digit (e.g. "1:a")
- NO introduction, NO reasoning, NO markdown, NO file paths in output
- cat codes: s=BSW static, b=BSW config, m=MCAL static, g=MCAL Cfg, a=APP, h=HSM, o=Other
- sec = optional short module tag; omit if none

Example (this is the ONLY acceptable response style):
1:a
2:g:Dio
3:b:ComM
"""

COMPACT_SYSTEM_PROMPT = """You are an automotive AUTOSAR/CUBAS file classifier.

Category codes:
  s = BSW static Code
  b = BSW config Code
  m = MCAL static code
  g = MCAL Cfg code
  a = APP code (Application, Bootloader project logic)
  h = HSM
  o = Other

""" + COMPACT_PROTOCOL_INSTRUCTIONS
def ParseInputParameter(PrjCfgKeyList):
    parser = argparse.ArgumentParser(description="Extract source and include files from compile_commands.json")
    parser.add_argument("-j", "--json_path", dest="json_path", type=str, help="Absolute path to compile_commands.json")
    parser.add_argument("--project_code", dest="project_code", type=str, help="Project code name, e.g. Seres")
    parser.add_argument("--branch_code", dest="branch_code", type=str, help="Branch code name, e.g. BM")
    parser.add_argument("-p", "--project", dest="project", type=str.upper, help="Project name", choices=PrjCfgKeyList)
    parser.add_argument("-o", "--buildPartition", dest="partitionType", type=str.upper, help="Build partition", choices=['BM', 'BL', 'BLU', 'APP', 'HSM', 'HSMU', 'BODA'])
    parser.add_argument("-t", "--buildType", dest="BUILD_TYPE", type=str.upper, help="Build type", choices=["DEBUG", "RELEASE"], default="DEBUG")
    parser.add_argument("-bv", "--bswVendor", dest="bswVendor", type=str.upper, help="BSW vendor", choices=["VECTOR", "CUBAS"], default="VECTOR")
    parser.add_argument("-tc", "--cpu_type", dest="cpu_type", help="Chip model", choices=["TC39X", "TC38X", "TC37X"], default="TC37X")
    parser.add_argument("-w", "--workdir", dest="workdir", type=str, help="Working directory (defaults to script's directory)")
    return parser.parse_args()


def build_output_dir(workdir, args):
    project = args.project if args.project else "UNKNOWN"
    cpu = args.cpu_type if args.cpu_type else "TC37X"
    partition = args.partitionType if args.partitionType else "UNKNOWN"
    build_type = args.BUILD_TYPE if args.BUILD_TYPE else "DEBUG"
    vendor = args.bswVendor if args.bswVendor else "CUBAS"

    vendor_formatted = vendor.capitalize()
    build_type_lower = build_type.lower()

    if project not in PROJECT_PREFIX_MAP:
        print("Error: unknown project '{}', valid: {}".format(project, list(PROJECT_PREFIX_MAP.keys())))
        sys.exit(1)
    prefix = PROJECT_PREFIX_MAP[project]
    dirname = "{}{}_{}_{}_{}_{}".format(prefix, project, cpu, partition, build_type_lower, vendor_formatted)
    output_dir = os.path.join(workdir, dirname)
    if not os.path.isdir(output_dir):
        print("Error: directory not found: {}".format(output_dir))
        sys.exit(1)
    return output_dir


def select_compile_commands_json(initial_dir):
    try:
        from tkinter import Tk, filedialog
    except ImportError:
        print("Error: tkinter is not available, cannot open file dialog.")
        sys.exit(1)

    root = Tk()
    root.withdraw()
    root.update()
    json_path = filedialog.askopenfilename(
        title="Select compile_commands.json",
        initialdir=initial_dir,
        filetypes=[("compile_commands.json", "compile_commands.json"), ("JSON files", "*.json"), ("All files", "*.*")],
    )
    root.destroy()

    if not json_path:
        print("Error: compile_commands.json selection cancelled.")
        sys.exit(1)
    return json_path


def get_compile_commands_json_path(output_dir, args=None):
    if args and getattr(args, 'json_path', None):
        return args.json_path
    if SELECT_COMPILE_COMMANDS_BY_DIALOG:
        return select_compile_commands_json(output_dir)
    return os.path.join(output_dir, "compile_commands.json")


def classify_source_file(filepath):
    norm = filepath.replace('\\', '/')
    basename = filepath.split('\\')[-1].split('/')[-1]

    # HSM (high priority)
    if 'EcuCybSec' in filepath or 'ecy_hsm' in filepath or 'ecy_hsm_IFX' in filepath or 'CybSec' in filepath or 'rbHsm' in filepath:
        sec = 'Host_Applet' if 'Host_Applet' in norm else 'Host_Proxy' if 'Host_Proxy' in norm else 'CSAI'
        return 'HSM', 'Path contains EcuCybSec/ecy_hsm', sec

    # MCAL Cfg code: generated _out/ files
    if '_out/' in norm:
        mcal_pats = ['Dio_', 'Mcu_', 'Port_', 'Adc_', 'Spi_', 'Wdg_', 'rba_Dma_', 'rba_Gtm_', 'Fls_']
        bsw_pats = ['ComM_', 'PduR_', 'Dcm_', 'NvM_', 'Fee_', 'Fls_', 'MemIf_', 'Crc_']
        if any(basename.startswith(mp) for mp in mcal_pats):
            return 'MCAL Cfg code', 'Generated in _out/ for MCAL module', basename
        elif any(basename.startswith(bs) for bs in bsw_pats):
            return 'BSW config Code', 'Generated in _out/ for BSW module', basename
        else:
            return 'MCAL Cfg code', 'Generated in _out/', basename

    # MCAL static
    if '/Mcal/' in norm and '/src/' in norm:
        mcal_modules = ['Dio', 'Mcu', 'Port', 'Adc', 'Spi', 'Wdg', 'Fls', 'rba_Dma', 'rba_Gtm', 'rba_McalSrv', 'rba_Reg']
        mod = 'Mcal'
        for m in mcal_modules:
            if m in norm:
                mod = m
                break
        return 'MCAL static code', 'Path contains /Mcal/ with /src/', mod

    # BSW static
    if '/BswLib/' in norm or '/SrvLibs/' in norm:
        if '/BswLib/' in norm:
            bsw_mods = ['rba_BswSrv', 'rba_MemLay', 'rba_Reset']
        else:
            bsw_mods = ['Bfx']
        mod = 'BSW'
        for m in bsw_mods:
            if m in norm:
                mod = m
                break
        return 'BSW static Code', 'Path under BswLib/SrvLibs', mod

    # APP code: BL project + Application
    if 'Bootloader/Cubas_Fbl/' in norm or 'Bootloader/cnconvbase/Bootloader/' in norm or 'Bootloader/cnconvbase/BootManager/' in norm:
        return 'APP code', 'Path under Bootloader/Cubas_Fbl or BootManager', 'BL project logic'
    if '/Boot_Manager/' in norm:
        return 'APP code', 'Path under Boot_Manager', 'BL project logic'
    if '/Application/' in norm or 'safety-applications' in norm:
        return 'APP code', 'Path under Application or safety-applications', None

    return 'Other', 'No matching category rule', None





def load_ai_config(script_dir):
    """Load AI config from ai_config.json.
    Returns dict with keys: api_key, model, api_url, or None on failure.
    """
    config_path = os.path.join(script_dir, AI_CONFIG_FILENAME)
    if not os.path.isfile(config_path):
        print("Warning: {} not found, AI classification disabled".format(AI_CONFIG_FILENAME))
        return None
    try:
        with open(config_path, encoding='utf-8') as f:
            cfg = json.load(f)
    except (json.JSONDecodeError, IOError):
        print("Warning: {} is invalid, AI classification disabled".format(AI_CONFIG_FILENAME))
        return None
    api_key = (cfg.get("api_key", "") or "").strip()
    if not api_key:
        print("Warning: ai_config.json api_key is empty, AI classification disabled")
        return None
    model = cfg.get("model", "Qwen3.6-35B-A3B-F8.gguf")
    api_url = (cfg.get("api_url", "") or "").strip() or None
    return {"api_key": api_key, "model": model, "api_url": api_url}



def _load_ai_system_prompt(script_dir):
    """Load AI classification system prompt from SKILL.md at runtime.
    Falls back to a minimal prompt if SKILL.md is missing.
    """
    skill_path = os.path.join(script_dir, SKILL_MD_FILENAME)
    if not os.path.isfile(skill_path):
        print("Warning: {} not found, using fallback prompt".format(SKILL_MD_FILENAME))
        return "You are an embedded automotive software expert. Classify .c/.h files into BSW static Code, BSW config Code, MCAL static code, MCAL Cfg code, APP code, HSM, and Other."
    try:
        with open(skill_path, encoding="utf-8") as f:
            text = f.read()
    except IOError:
        print("Warning: could not read {}, using fallback prompt".format(SKILL_MD_FILENAME))
        return "You are an embedded automotive software expert. Classify .c/.h files into BSW static Code, BSW config Code, MCAL static code, MCAL Cfg code, APP code, HSM, and Other."

    # Extract content after the "---" closing frontmatter and heading
    idx = text.find("# BSW Code Classifier")
    if idx != -1:
        text = text[idx + len("# BSW Code Classifier"):].lstrip("\n")
    return text



def _build_classify_system_prompt(script_dir):
    if AI_USE_COMPACT_PROMPT:
        return COMPACT_SYSTEM_PROMPT
    return _load_ai_system_prompt(script_dir) + "\n\n" + COMPACT_PROTOCOL_INSTRUCTIONS


def _build_classify_user_message(filepaths):
    """Build user message with numbered paths."""
    lines = [
        "Classify {} files. Input: <id>|<path> per line.".format(len(filepaths)),
        "Output: <id>:<cat>[:<sec]> per line ONLY. Start with '1:' — no other text.\n",
        "FILES:",
    ]
    for idx, path in enumerate(filepaths, 1):
        lines.append("{}|{}".format(idx, path))
    if AI_DISABLE_THINKING:
        lines.append("/no_think")
    return "\n".join(lines)


def _api_extra_body():
    """Extra API params to disable thinking on compatible local servers (Qwen3, etc.)."""
    if not AI_DISABLE_THINKING:
        return None
    return {
        "enable_thinking": False,
        "chat_template_kwargs": {"enable_thinking": False},
    }


def _strip_response_noise(raw):
    """Remove thinking blocks, markdown fences, and other non-classification text."""
    text = raw or ""
    for pat in (
        r'<\s*think\s*>.*?<\s*/\s*think\s*>',
        r'<\|think\|>.*?<\|/think\|>',
        r'<\s*reasoning\s*>.*?<\s*/\s*reasoning\s*>',
    ):
        text = re.sub(pat, '', text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r'```(?:json|text|plaintext)?\s*', '', text)
    text = re.sub(r'```\s*', '', text)
    return text.strip()


def _resolve_category_code(cat_raw):
    """Map single-letter code, full name, or fuzzy text to canonical category name."""
    if not cat_raw:
        return 'Other'
    cat_raw = str(cat_raw).strip().strip('`').rstrip('.')
    code = cat_raw.lower()
    if code in CATEGORY_CODE_TO_NAME:
        return CATEGORY_CODE_TO_NAME[code]
    if cat_raw in CATEGORY_NAME_TO_CODE:
        return cat_raw
    if len(code) == 1 and code in CATEGORY_CODE_TO_NAME:
        return CATEGORY_CODE_TO_NAME[code]
    fuzzy_rules = (
        ('bsw static', 'BSW static Code'),
        ('bsw config', 'BSW config Code'),
        ('mcal static', 'MCAL static code'),
        ('mcal cfg', 'MCAL Cfg code'),
        ('mcal config', 'MCAL Cfg code'),
        ('bootloader', 'APP code'),
        ('boot manager', 'APP code'),
        ('boot_manager', 'APP code'),
        ('application', 'APP code'),
        ('app code', 'APP code'),
        ('hsm', 'HSM'),
        ('cybsec', 'HSM'),
        ('other', 'Other'),
    )
    for needle, name in fuzzy_rules:
        if needle in code:
            return name
    if code in ('app', 'ap'):
        return 'APP code'
    if code in ('mcal', 'm'):
        return 'MCAL static code'
    if code in ('bsw', 'b'):
        return 'BSW static Code'
    return 'Other'


def _store_classification(results, idx, cat_raw, secondary, id_to_path):
    if idx not in id_to_path:
        return
    cat = _resolve_category_code(cat_raw)
    if secondary == '':
        secondary = None
    path = id_to_path[idx]
    results[path] = {'category': cat, 'evidence': 'AI classified', 'secondary': secondary}


def _parse_compact_line(line, id_to_path, results):
    """Parse one line in id:cat[:sec] / id|cat|sec / id,cat,sec / id cat sec format."""
    line = line.strip()
    if not line or line.startswith('#'):
        return False

    m = re.match(r'^(\d+)\s*[:|,]\s*([A-Za-z]+(?:\s+[A-Za-z]+)*)\s*(?:[:|,]\s*(.*))?$', line)
    if m:
        idx = int(m.group(1))
        cat_raw = m.group(2).strip()
        secondary = (m.group(3) or '').strip() or None
        if len(cat_raw) == 1 or cat_raw.lower() in CATEGORY_CODE_TO_NAME or cat_raw in CATEGORY_NAME_TO_CODE:
            _store_classification(results, idx, cat_raw, secondary, id_to_path)
            return True
        return False

    m = re.match(r'^(\d+)\s+([sbmgahoSBMGAHO])\b(?:\s+(.*))?$', line, re.IGNORECASE)
    if m:
        _store_classification(results, int(m.group(1)), m.group(2), (m.group(3) or '').strip() or None, id_to_path)
        return True

    # Verbose: "1. `path` -> APP code" or "1. path -> Bootloader"
    m = re.match(r'^(\d+)\.\s+.*?->\s*(.+)$', line)
    if m:
        _store_classification(results, int(m.group(1)), m.group(2).strip(), None, id_to_path)
        return True

    m = re.match(r'^(\d+)\)\s+.*?->\s*(.+)$', line)
    if m:
        _store_classification(results, int(m.group(1)), m.group(2).strip(), None, id_to_path)
        return True

    # Windows path in output: match trailing category after last colon
    if ':' in line:
        left, right = line.rsplit(':', 1)
        cat_part = right.strip()
        if len(cat_part) <= 20 and cat_part.lower() in CATEGORY_CODE_TO_NAME:
            norm_left = left.replace('\\', '/').lower()
            for idx, path in id_to_path.items():
                if norm_left.endswith(path.replace('\\', '/').lower()) or path.replace('\\', '/').lower().endswith(norm_left):
                    sec = None
                    _store_classification(results, idx, cat_part, sec, id_to_path)
                    return True
    return False


def _parse_inline_protocol(raw, id_to_path):
    """Scan full text for embedded '1:a' lines (e.g. inside thinking blobs)."""
    results = {}
    if not raw:
        return results
    pattern = re.compile(
        r'(?:^|[\n\r])\s*(\d+)\s*:\s*([sbmgaho])(?:\s*:\s*([^\s\n\r`]+))?\s*(?=[\n\r]|$)',
        re.IGNORECASE | re.MULTILINE,
    )
    for m in pattern.finditer(raw):
        idx = int(m.group(1))
        secondary = m.group(3).strip() if m.group(3) else None
        _store_classification(results, idx, m.group(2), secondary, id_to_path)
    return results


def _parse_compact_classification(raw, id_to_path):
    """Parse compact protocol response into {filepath: {category, evidence, secondary}}."""
    results = {}
    text = _strip_response_noise(raw)
    for line in text.splitlines():
        _parse_compact_line(line, id_to_path, results)
    return results


def _parse_numeric_json(raw, id_to_path):
    """Parse {"1":"b", "2":"g:Dio"} or [{"id":1,"cat":"b"}] style responses."""
    text = _strip_response_noise(raw)
    json_start = text.find('{')
    arr_start = text.find('[')
    start = json_start if json_start != -1 and (arr_start == -1 or json_start < arr_start) else arr_start
    if start == -1:
        return {}

    decoder = json.JSONDecoder()
    try:
        data, _ = decoder.raw_decode(text[start:])
    except json.JSONDecodeError:
        return {}

    results = {}
    if isinstance(data, dict):
        for key, value in data.items():
            try:
                idx = int(key)
            except (TypeError, ValueError):
                continue
            if isinstance(value, dict):
                cat, _, secondary = _parse_ai_classification_entry(value)
                _store_classification(results, idx, cat, secondary, id_to_path)
            elif isinstance(value, str):
                parts = value.split(':', 1)
                cat_raw = parts[0]
                secondary = parts[1].strip() if len(parts) > 1 else None
                _store_classification(results, idx, cat_raw, secondary, id_to_path)
    elif isinstance(data, list):
        for item in data:
            if not isinstance(item, dict):
                continue
            idx = item.get('id') or item.get('ID') or item.get('idx')
            if idx is None:
                continue
            cat = item.get('cat') or item.get('category') or item.get('Category')
            secondary = item.get('sec') or item.get('secondary') or item.get('Secondary')
            _store_classification(results, int(idx), cat, secondary, id_to_path)
    return results


def _parse_json_classification(raw, id_to_path):
    """Fallback: parse legacy JSON response keyed by filepath."""
    text = _strip_response_noise(raw)
    json_start = text.find('{')
    json_end = text.rfind('}')
    if json_start == -1 or json_end == -1:
        return {}
    try:
        batch_result = json.loads(text[json_start:json_end + 1])
    except json.JSONDecodeError:
        return {}
    if not isinstance(batch_result, dict):
        return {}
    results = {}
    for path, value in batch_result.items():
        if isinstance(path, str) and path.isdigit():
            idx = int(path)
            if isinstance(value, str):
                parts = value.split(':', 1)
                _store_classification(results, idx, parts[0], parts[1] if len(parts) > 1 else None, id_to_path)
            else:
                cat, evidence, secondary = _parse_ai_classification_entry(value)
                _store_classification(results, idx, cat, secondary, id_to_path)
            continue
        cat, evidence, secondary = _parse_ai_classification_entry(value)
        results[path] = {'category': cat, 'evidence': evidence, 'secondary': secondary}
    return results


def _parse_classification_response(raw, id_to_path):
    """Try all supported response formats and merge results."""
    parsers = (
        _parse_inline_protocol,
        _parse_compact_classification,
        _parse_numeric_json,
        lambda r, m: _parse_json_classification(r, m),
    )
    merged = {}
    for parser in parsers:
        for path, value in parser(raw, id_to_path).items():
            merged.setdefault(path, value)
    return merged


def _batch_success_rate(results, batch_total):
    return len(results) / batch_total if batch_total else 1.0


def _save_ai_debug(raw, output_dir, timestamp, finish_reason=None, batch_num=None):
    if not output_dir:
        return None
    suffix = "_{}".format(batch_num) if batch_num is not None else ""
    debug_path = os.path.join(output_dir, "AI_classify_debug_{}{}.txt".format(timestamp, suffix))
    with open(debug_path, 'w', encoding='utf-8') as f:
        f.write("finish_reason: {}\n\n".format(finish_reason or 'unknown'))
        f.write(raw or '(empty response)')
    return debug_path


def _classify_one_batch(client, model, system_content, batch_paths, batch_num, total_batches, depth=0):
    """Send one batch to LLM and return {filepath: classification}."""
    id_to_path = {i: p for i, p in enumerate(batch_paths, 1)}
    batch_total = len(batch_paths)
    user_msg = _build_classify_user_message(batch_paths)
    max_tokens = min(max(batch_total * 20 + 1024, 2048), 65536)

    indent = "    " * depth
    label = "{}Batch {}/{} ({} files, max_tokens={})...".format(
        indent, batch_num, total_batches, batch_total, max_tokens)
    print(label, end="", flush=True)

    request_kwargs = {
        "model": model,
        "max_tokens": max_tokens,
        "temperature": 0,
        "messages": [
            {"role": "system", "content": system_content},
            {"role": "user", "content": user_msg},
        ],
    }
    extra = _api_extra_body()
    if extra:
        request_kwargs["extra_body"] = extra

    try:
        resp = client.chat.completions.create(**request_kwargs)
    except Exception as e:
        print(" FAILED: {}".format(e))
        return {}, '', None
    # print("resp.usage.prompt_tokens:{}".format(resp.usage.prompt_tokens))
    # print("resp.usage.completion_tokens:{}".format(resp.usage.completion_tokens))
    # print("resp.usage.total_tokens:{}".format(resp.usage.total_tokens))
#     resp结构
# ├── id
# ├── model
# ├── usage
# └── choices   # 列表
#     └── [0]
#         ├── finish_reason
#         ├── index
#         └── message
#             ├── role
#             ├── content
#             ├── reasoning               # 有些服务才有
#             └── reasoning_content       # 有些服务才有
    choice = resp.choices[0]
    message = choice.message
    content = message.content or ""
    reasoning = getattr(message, 'reasoning_content', None) or getattr(message, 'reasoning', None) or ""
    finish_reason = getattr(choice, 'finish_reason', None)

    combined = "\n".join(part for part in (content, reasoning) if part)
    results = _parse_classification_response(combined, id_to_path)

    raw = content if content.strip() else reasoning
    print(" OK ({}/{})".format(len(results), batch_total))
    if len(results) < batch_total and finish_reason == 'length':
        print("{}  Hint: batch {} truncated".format(indent, batch_num))

    if AI_RETRY_SPLIT and _batch_success_rate(results, batch_total) < 0.8 and batch_total > 5:
        print("{}  Retrying batch {} as two smaller sub-batches...".format(indent, batch_num))
        mid = batch_total // 2
        r1, _, _ = _classify_one_batch(
            client, model, system_content, batch_paths[:mid], batch_num, total_batches, depth + 1,
        )
        r2, _, _ = _classify_one_batch(
            client, model, system_content, batch_paths[mid:], batch_num, total_batches, depth + 1,
        )
        results.update(r1)
        results.update(r2)

    return results, raw, finish_reason


def ai_classify_files(filepaths, api_key, system_prompt=None, api_url=None, model="gpt-4o", debug_dir=None, timestamp=None):
    """Classify file paths via compact numbered protocol, batched for local LLMs."""
    try:
        from openai import OpenAI
    except ImportError:
        print("Error: openai SDK not installed. Run: pip install openai")
        sys.exit(1)

    client_kwargs = {"api_key": api_key}
    if api_url:
        client_kwargs["base_url"] = api_url
    client = OpenAI(**client_kwargs, timeout=600, max_retries=1)

    unique_paths = list(dict.fromkeys(filepaths))
    total = len(unique_paths)
    system_content = system_prompt or COMPACT_SYSTEM_PROMPT
    ts = timestamp or datetime.now().strftime("%Y%m%d_%H%M%S")

    batch_size = AI_BATCH_SIZE if AI_BATCH_SIZE > 0 else total
    total_batches = (total + batch_size - 1) // batch_size
    if total_batches > 1:
        print("  Splitting {} files into {} batches (size={})".format(total, total_batches, batch_size))

    all_results = {}
    debug_saved = False

    for batch_idx, start in enumerate(range(0, total, batch_size), 1):
        batch_paths = unique_paths[start:start + batch_size]
        batch_results, raw, finish_reason = _classify_one_batch(
            client, model, system_content, batch_paths, batch_idx, total_batches,
        )
        all_results.update(batch_results)

        if len(batch_results) == 0 and raw:
            preview = raw.replace('\n', '\\n')[:300]
            print("    Response preview: {!r}".format(preview))
            _save_ai_debug(raw, debug_dir, ts, finish_reason, batch_idx)
            debug_saved = True

    print("  AI classified {}/{} files".format(len(all_results), total))
    if len(all_results) < total:
        print("  Warning: {} files will use rule-based fallback".format(total - len(all_results)))
        if len(all_results) == 0 and not debug_saved:
            _save_ai_debug('', debug_dir, ts, 'no_results')
    return all_results


def _parse_ai_classification_entry(value):
    """Normalize AI result value to (category, evidence, secondary)."""
    if isinstance(value, dict):
        cat = (value.get('Category') or value.get('category') or 'Other')
        evidence = value.get('Evidence') or value.get('evidence') or 'AI classified'
        secondary = value.get('Secondary') or value.get('secondary')
        if secondary == '':
            secondary = None
        return cat, evidence, secondary
    return value, 'AI classified', None


def write_category_excel(json_path, output_dir, timestamp, ai_classifications=None, excel_filename=None):
    with open(json_path, encoding='utf-8') as f:
        data = json.load(f)

    categories = [
        'BSW static Code',
        'BSW config Code',
        'MCAL static code',
        'MCAL Cfg code',
        'APP code',
        'HSM',
        'Other',
    ]

    grouped = {c: [] for c in categories}

    for item in data:
        filepath = item.get('file', '')
        if not (filepath.endswith('.c') or filepath.endswith('.h')):
            continue
        if ai_classifications and filepath in ai_classifications:
            cat, evidence, secondary = _parse_ai_classification_entry(ai_classifications[filepath])
            if cat not in grouped:
                grouped[cat] = []
        else:
            cat, evidence, secondary = classify_source_file(filepath)
        grouped[cat].append((filepath, evidence, secondary))

    # AI 返回的新分类加入 categories 列表
    for cat in grouped:
        if cat not in categories:
            categories.append(cat)

    if excel_filename:
        excel_path = os.path.join(output_dir, excel_filename)
    else:
        excel_path = os.path.join(output_dir, "ModuleSource_{}.xlsx".format(timestamp))

    try:
        import openpyxl
        from openpyxl.styles import PatternFill, Border, Side, Font, Alignment
    except ImportError:
        print("Error: openpyxl not installed. pip install openpyxl")
        sys.exit(1)

    # 每类的浅色背景填充
    category_fills = {
        'BSW static Code': PatternFill(start_color='E2F0D9', end_color='E2F0D9', fill_type='solid'),
        'BSW config Code': PatternFill(start_color='D6E9F0', end_color='D6E9F0', fill_type='solid'),
        'MCAL static code': PatternFill(start_color='FCE4D6', end_color='FCE4D6', fill_type='solid'),
        'MCAL Cfg code': PatternFill(start_color='EBD5F0', end_color='EBD5F0', fill_type='solid'),
        'APP code': PatternFill(start_color='FFF2CC', end_color='FFF2CC', fill_type='solid'),
        'HSM': PatternFill(start_color='DDEBF7', end_color='DDEBF7', fill_type='solid'),
        'Other': PatternFill(start_color='F2F2F2', end_color='F2F2F2', fill_type='solid'),
    }

    # 字体
    header_font = Font(name='Microsoft YaHei', size=12, bold=True)
    category_font = Font(name='Microsoft YaHei', size=11, bold=True)
    normal_font = Font(name='Microsoft YaHei', size=10)

    # 标题栏背景色
    header_fill = PatternFill(start_color='4472C4', end_color='4472C4', fill_type='solid')
    header_font_white = Font(name='Microsoft YaHei', size=12, bold=True, color='FFFFFF')

    # 边框
    thin = Side(style='thin', color='808080')
    thick = Side(style='thick', color='4472C4')
    all_borders = Border(left=thin, right=thin, top=thin, bottom=thin)
    bottom_thick = Border(bottom=thick)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Module Source'

    # 标题行
    for col, val in enumerate(['Category', 'File Path', 'Evidence', 'Secondary'], 1):
        cell = ws.cell(row=1, column=col, value=val)
        cell.font = header_font_white
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal='center')
        cell.border = all_borders

    current_row = 2
    first_row = current_row
    for cat in categories:
        items = sorted(grouped[cat], key=lambda x: x[0])
        if not items:
            continue
        fill = category_fills.get(cat) or PatternFill(start_color='F2F2F2', end_color='F2F2F2', fill_type='solid')
        row_count = len(items)
        last_row = current_row + row_count - 1

        if row_count > 1:
            ws.merge_cells(start_row=current_row, start_column=1, end_row=last_row, end_column=1)
            merged_cell = ws.cell(row=current_row, column=1)
            merged_cell.value = cat
            merged_cell.font = category_font
        else:
            ws.cell(row=current_row, column=1, value=cat)
        ws.cell(row=current_row, column=1).fill = fill

        for j, item in enumerate(items):
            row = current_row + j
            ws.cell(row=row, column=2, value=item[0])
            ws.cell(row=row, column=3, value=item[1])
            ws.cell(row=row, column=4, value=item[2] or '')
            for col_idx in range(1, 5):
                cell = ws.cell(row=row, column=col_idx)
                cell.fill = fill
                cell.font = normal_font

        # 外侧框线：每个分类块加完整边框
        top_border = Border(top=thick, left=thin, right=thin, bottom=thin)
        bottom_border = Border(bottom=thick, left=thin, right=thin, top=thin)
        for c in range(1, 5):
            ws.cell(row=current_row, column=c).border = top_border
            if current_row != last_row:
                ws.cell(row=last_row, column=c).border = bottom_border

        current_row = last_row + 1

    ws.column_dimensions['A'].width = 20
    ws.column_dimensions['B'].width = 120
    ws.column_dimensions['C'].width = 50
    ws.column_dimensions['D'].width = 30

    wb.save(excel_path)
    return excel_path


def extract_from_dir(output_dir, args=None, ai_config=None, script_dir=None):
    json_path = get_compile_commands_json_path(output_dir, args)
    if not os.path.isfile(json_path):
        print("Error: compile_commands.json not found: {}".format(json_path))
        sys.exit(1)

    # 动态推导 FTAgent/Output 目录路径 (脚本位于 FTAgent/Skill/SourceFileClassify/extract_files.py)
    current_script_dir = os.path.dirname(os.path.abspath(__file__))
    ftagent_output_dir = os.path.abspath(os.path.join(current_script_dir, "..", "..", "Output"))
    if not os.path.exists(ftagent_output_dir):
        os.makedirs(ftagent_output_dir)
    
    # 强制将输出目录重定向到 FTAgent/Output
    output_dir = ftagent_output_dir
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    # 构建基础名称
    base_name = ""
    excel_filename = None
    if args:
        if getattr(args, 'project_code', None) and getattr(args, 'branch_code', None):
            # 去除可能存在的双引号或单引号
            p_code = args.project_code.replace(" ", "_").strip('"\'')
            b_code = args.branch_code.replace(" ", "_").strip('"\'')
            # 格式：Seres_BM_SourceFile_*年月日时分*.xlsx
            excel_filename = "{}_{}_SourceFile_{}.xlsx".format(p_code, b_code, timestamp)
        else:
            project = args.project if args.project else "UNKNOWN"
            cpu = args.cpu_type if args.cpu_type else "TC37X"
            partition = args.partitionType if args.partitionType else "UNKNOWN"
            build_type = args.BUILD_TYPE.lower() if args.BUILD_TYPE else "debug"
            vendor = args.bswVendor.capitalize() if args.bswVendor else "Cubas"
            base_name = "{}_{}_{}_{}_{}_".format(project, cpu, partition, build_type, vendor)

    source_file = os.path.join(output_dir, "AllSource_{}{}.txt".format(base_name, timestamp))
    include_file = os.path.join(output_dir, "AllHeaderInclude_{}{}.txt".format(base_name, timestamp))

    with open(json_path, encoding='utf-8') as f:
        data = json.load(f)

    with open(source_file, 'w', encoding='utf-8') as out:
        for item in data:
            if 'file' in item:
                out.write(item['file'] + '\n')

    count = sum(1 for _ in open(source_file))

    include_dirs = set()
    for item in data:
        for p in item.get('command', '').split():
            if p.startswith('-I') and len(p) > 2:
                include_dirs.add(p[2:])

    with open(include_file, 'w', encoding='utf-8') as out:
        for d in sorted(include_dirs):
            out.write(d + '\n')

    # AI classification
    ai_classifications = None
    if USE_AI_CLASSIFY and ai_config:
        print("Running AI classification on {} files...".format(count))
        filepaths = [item['file'] for item in data if item.get('file', '').endswith(('.c', '.h'))]
        system_prompt = _build_classify_system_prompt(script_dir) if script_dir else COMPACT_SYSTEM_PROMPT
        ai_classifications = ai_classify_files(
            filepaths,
            api_key=ai_config["api_key"],
            system_prompt=system_prompt,
            model=ai_config.get("model", "gpt-4o"),
            api_url=ai_config.get("api_url"),
            debug_dir=output_dir,
            timestamp=timestamp,
        )

    excel_path = write_category_excel(json_path, output_dir, base_name + timestamp, ai_classifications, excel_filename)

    print("Extract Source/Header files done.")
    print("Module classification Excel: {}".format(excel_path))
    return source_file, include_file, count, len(include_dirs), excel_path


def has_build_partition_arg(argv):
    return any(arg == '-o' or arg.startswith('-o') or arg == '--buildPartition' or arg.startswith('--buildPartition=') for arg in argv)


if __name__ == '__main__':
    script_dir = os.path.dirname(os.path.abspath(__file__))

    args = ParseInputParameter(PrjCfgKeyList)

    if args.json_path:
        # 如果直接传了 json 路径，直接将输出目录设置为 json 文件所在文件夹
        if os.path.isfile(args.json_path):
            output_dir = os.path.dirname(os.path.abspath(args.json_path))
        else:
            print("Error: json_path does not exist: {}".format(args.json_path))
            sys.exit(1)
    elif SELECT_COMPILE_COMMANDS_BY_DIALOG:
        output_dir = script_dir
    else:
        if not has_build_partition_arg(sys.argv[1:]):
            sys.exit(0)

        workdir = args.workdir if args.workdir else script_dir
        # 清洗掉路径末尾的引号、反斜杠等脏字符
        workdir = workdir.rstrip('\\/"')
        if not os.path.isdir(workdir):
            print("Error: working directory not found: {}".format(workdir))
            sys.exit(1)
        output_dir = build_output_dir(workdir, args)

    if USE_AI_CLASSIFY:
        ai_config = load_ai_config(script_dir)
    else:
        ai_config = None

    # 传入 args 供文件名拼接使用
    extract_from_dir(output_dir, args=args, ai_config=ai_config, script_dir=script_dir)