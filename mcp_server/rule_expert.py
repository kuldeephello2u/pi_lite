import re
import time
import signal
from typing import Dict, Any, List, Tuple
from pathlib import Path
from contextlib import contextmanager

class TimeoutException(Exception):
    pass

@contextmanager
def timeout_limit(seconds: float):
    def signal_handler(signum, frame):
        raise TimeoutException("Complexity timeout exceeded")
    
    # Only set itimer if we are in the main thread (signals are main-thread only in Python)
    import threading
    is_main = threading.current_thread() is threading.main_thread()
    
    if is_main:
        try:
            old_handler = signal.signal(signal.SIGALRM, signal_handler)
            signal.setitimer(signal.ITIMER_REAL, seconds)
        except Exception:
            is_main = False
            
    try:
        yield
    finally:
        if is_main:
            try:
                signal.setitimer(signal.ITIMER_REAL, 0)
                signal.signal(signal.SIGALRM, old_handler)
            except Exception:
                pass

class Rule:
    def __init__(
        self,
        rule_id: str,
        pattern: str,
        description: str,
        severity: str = "medium",
        multiline: bool = False,
        max_window_lines: int = 50,
        max_window_bytes: int = 8192,
        dotall: bool = True,
        suggested_action: str = ""
    ):
        self.rule_id = rule_id
        self.pattern_str = pattern
        self.description = description
        self.severity = severity
        self.multiline = multiline
        self.max_window_lines = max_window_lines
        self.max_window_bytes = max_window_bytes
        self.dotall = dotall
        self.suggested_action = suggested_action
        
        # Compile pattern
        flags = 0
        if dotall and multiline:
            flags |= re.DOTALL
        self.regex = re.compile(pattern, flags)

class MatchResult:
    def __init__(
        self,
        rule_id: str,
        filepath: str,
        start_line: int,
        end_line: int,
        matched_text: str,
        description: str,
        severity: str,
        suggested_action: str
    ):
        self.rule_id = rule_id
        self.filepath = filepath
        self.start_line = start_line
        self.end_line = end_line
        self.matched_text = matched_text
        self.description = description
        self.severity = severity
        self.suggested_action = suggested_action

    def to_dict(self) -> Dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "filepath": self.filepath,
            "start_line": self.start_line,
            "end_line": self.end_line,
            "matched_text": self.matched_text.strip(),
            "why_it_matched": self.description,
            "severity": self.severity,
            "suggested_next_action": self.suggested_action
        }

class RuleExpert:
    def __init__(self, rules: List[Rule] = None):
        self.rules = rules or []

    def add_rule(self, rule: Rule):
        self.rules.append(rule)

    def scan_file(self, filepath: Path) -> List[MatchResult]:
        results = []
        try:
            content = filepath.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return results

        lines = content.splitlines(keepends=True)
        num_lines = len(lines)

        for rule in self.rules:
            if not rule.multiline:
                # Single-line scanning
                for i, line in enumerate(lines):
                    # Complexity length guard
                    if len(line) > 8192:
                        continue
                    try:
                        with timeout_limit(0.05):
                            match = rule.regex.search(line)
                    except TimeoutException:
                        continue
                    if match:
                        results.append(MatchResult(
                            rule_id=rule.rule_id,
                            filepath=str(filepath),
                            start_line=i + 1,
                            end_line=i + 1,
                            matched_text=line.strip(),
                            description=rule.description,
                            severity=rule.severity,
                            suggested_action=rule.suggested_action
                        ))
            else:
                # Bounded multi-line lookahead window scanning
                i = 0
                while i < num_lines:
                    window_lines = []
                    window_bytes = 0
                    line_count = 0
                    
                    while i + line_count < num_lines and line_count < rule.max_window_lines:
                        line_text = lines[i + line_count]
                        # Bounded byte window guard
                        if window_bytes + len(line_text.encode('utf-8', errors='ignore')) > rule.max_window_bytes:
                            break
                        window_lines.append(line_text)
                        window_bytes += len(line_text.encode('utf-8', errors='ignore'))
                        line_count += 1
                    
                    if not window_lines:
                        i += 1
                        continue

                    window_str = "".join(window_lines)
                    
                    # Deterministic timeout complexity guard (50ms per window)
                    try:
                        with timeout_limit(0.05):
                            match = rule.regex.search(window_str)
                    except TimeoutException:
                        # Exceeded complexity timeout limit, slide forward to prevent backtracking lockup
                        i += line_count
                        continue

                    if match:
                        match_start_char = match.start()
                        match_end_char = match.end()
                        
                        matched_text = match.group(0)
                        
                        before_match = window_str[:match_start_char]
                        match_lines = window_str[match_start_char:match_end_char]
                        
                        start_offset = before_match.count("\n")
                        match_line_count = match_lines.count("\n")
                        
                        if match_lines.endswith("\n") and match_line_count > 0:
                            match_line_count -= 1
                            
                        start_line = i + start_offset + 1
                        end_line = start_line + match_line_count
                        
                        results.append(MatchResult(
                            rule_id=rule.rule_id,
                            filepath=str(filepath),
                            start_line=start_line,
                            end_line=end_line,
                            matched_text=matched_text,
                            description=rule.description,
                            severity=rule.severity,
                            suggested_action=rule.suggested_action
                        ))
                        # Progress past the match line count to avoid redundant overlapping match firing
                        i += start_offset + match_line_count + 1
                    else:
                        i += 1
        return results

# Pre-defined production-ready contract matching rules
DEFAULT_RULES = [
    Rule(
        rule_id="fastapi_multiline_decorator",
        pattern=r"@app\.(get|post|put|delete|patch|websocket)\(\s*[\"']\/[^\"']*[\"']\s*(?:,[^)]+)?response_model\s*=\s*[a-zA-Z0-9_]+[^)]*\)",
        description="Multi-line FastAPI route decorator matches potential API boundaries.",
        severity="medium",
        multiline=True,
        max_window_lines=15,
        max_window_bytes=1024,
        suggested_action="Verify model schemas match frontend consumer code to prevent type drift."
    ),
    Rule(
        rule_id="dart_multiline_constructor",
        pattern=r"[a-zA-Z0-9_]+\.from[a-zA-Z0-9_]+\(\s*(?:[^)]+,\s*)?[a-zA-Z0-9_]+:\s*[^)]+\)",
        description="Multi-line Dart model deserializer/factory constructor signature matched.",
        severity="low",
        multiline=True,
        max_window_lines=20,
        max_window_bytes=2048,
        suggested_action="Validate parameter mappings against backend schema invariants."
    ),
    Rule(
        rule_id="multiline_binary_contract_constant",
        pattern=r"(?:const|final)\s+(?:[a-zA-Z0-9_<>]+\s+)?[a-zA-Z0-9_]+\s*=\s*\[\s*(?:['\"][a-zA-Z0-9_]+['\"]\s*,?\s*\n?\s*){3,}\]",
        description="Multi-line binary contract array constant declaration observed.",
        severity="high",
        multiline=True,
        max_window_lines=30,
        max_window_bytes=4096,
        suggested_action="Confirm columns and field counts match database column boundaries."
    )
]
