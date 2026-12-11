"""Declarative note templates and Markdown editing helpers."""

import re

from . import model


def fields(names):
    return [(label.partition(":")[0], label.partition(":")[2] or "text")
            for label in names.split("|") if label]


BUILTINS = {
    "Quick Note": fields(""),
    "Command Reference": fields("Command:command|Purpose|Syntax:code|Parameters:table|Example:code|"
                                "Expected output:output|Additional notes"),
    "Troubleshooting": fields("Environment|Error message:error|Expected behavior|Actual behavior|"
                              "Suspected cause|Root cause|Attempted solutions|Final solution|Verification|"
                              "Status:issue-status|Additional notes"),
    "Service Configuration": fields("Service type|Version or image|Container or instance name|Host|Ports|"
                                    "Network|Volumes|Configuration file references|Environment variable names|"
                                    "Credential reference:credential|Startup command:command|"
                                    "Verification command:command|Additional notes"),
    "Environment Setup": fields("Operating system|Dependencies|Prerequisites|Installation steps:checklist|"
                                "Configuration steps|Verification|Known limitations|Additional notes"),
    "Learning Notes": fields("Concept|Why it is useful|Syntax:code|Practical example:code|Key takeaways|"
                             "Common mistakes|Questions|References"),
    "Task Tracker": fields("Objective|Priority|Status:task-status|Requirements|Task checklist:checklist|"
                           "Blockers|Verification criteria|Next action|Additional notes"),
    "Project Workflow": fields("Objective|Prerequisites|Implementation steps:checklist|Expected results|"
                               "Verification procedure|Dependencies|Current status|Next stage"),
    "Project Overview": fields("Description|Objectives|Technology stack|Architecture|Important directories|"
                               "Current progress|Pending work|Important decisions|Next actions"),
    "Development Log": fields("Date|Objective|Work completed|Commands used:command|Problems encountered|"
                              "Decisions made|Results|Next actions"),
}
TASK_STATUSES = ("Pending", "In Progress", "Blocked", "Completed")
ISSUE_STATUSES = ("Unresolved", "Investigating", "Resolved")
SNIPPETS = {
    "heading": "## Heading\n", "text": "\n", "bullet": "- Item\n", "numbered": "1. Item\n",
    "todo": "- [ ] \n", "table": "| Name | Value |\n| --- | --- |\n|  |  |\n",
    "code": "```\n\n```\n", "command": "```sh\n\n```\n", "output": "```text\n\n```\n",
    "error": "```text\n\n```\n", "solution": "## Error\n\n## Solution\n",
    "warning": "> **Warning**\n", "info": "> **Information**\n", "tip": "> **Key takeaway**\n",
    "file": "`path/to/file`\n", "link": "[Label](https://example.invalid)\n", "divider": "---\n",
}
FIELD_TYPES = {
    "text": "", "command": SNIPPETS["command"], "code": SNIPPETS["code"], "output": SNIPPETS["output"],
    "error": SNIPPETS["error"], "checklist": SNIPPETS["todo"], "table": SNIPPETS["table"],
    "credential": "<!-- Use a password manager or secret manager reference. -->\n",
    "task-status": TASK_STATUSES[0] + "\n", "issue-status": ISSUE_STATUSES[0] + "\n",
}

PRESETS = {
    "Blank Notebook": (),
    "General Software Development": (
        ("Project Overview", "Project Overview"), ("Environment Setup", "Environment Setup"),
        ("Tasks", "Task Tracker"), ("Command Reference", "Command Reference"),
        ("Troubleshooting", "Troubleshooting"), ("Development Log", "Development Log")),
    "Docker and DevOps": (
        ("Infrastructure Overview", "Project Overview"), ("Container Registry", "Service Configuration"),
        ("Networks and Volumes", "Service Configuration"), ("Service Configuration", "Service Configuration"),
        ("Deployment Procedure", "Project Workflow"), ("Command Reference", "Command Reference"),
        ("Troubleshooting", "Troubleshooting"), ("Tasks", "Task Tracker")),
    "Data Engineering": (
        ("Project Overview", "Project Overview"), ("Data Sources", "Learning Notes"),
        ("Database Schemas", "Service Configuration"), ("Service Configuration", "Service Configuration"),
        ("ETL Pipeline", "Project Workflow"), ("Data Validation", "Project Workflow"),
        ("Command Reference", "Command Reference"), ("Troubleshooting", "Troubleshooting"),
        ("Tasks", "Task Tracker")),
    "Robotics and ROS 2": (
        ("Robot Overview", "Project Overview"), ("Hardware Configuration", "Service Configuration"),
        ("ROS Packages", "Environment Setup"), ("Topics and Services", "Command Reference"),
        ("Launch Commands", "Command Reference"), ("Parameters", "Service Configuration"),
        ("Experiment Log", "Development Log"), ("Troubleshooting", "Troubleshooting"), ("Tasks", "Task Tracker")),
    "Machine Learning": (
        ("Project Overview", "Project Overview"), ("Dataset Information", "Learning Notes"),
        ("Model Architecture", "Project Overview"), ("Training Configuration", "Service Configuration"),
        ("Experiment Results", "Development Log"), ("Evaluation Metrics", "Learning Notes"),
        ("Troubleshooting", "Troubleshooting"), ("Tasks", "Task Tracker")),
    "Learning and Practice": (
        ("Learning Objectives", "Task Tracker"), ("Concepts", "Learning Notes"),
        ("Commands and Syntax", "Command Reference"), ("Practical Examples", "Learning Notes"),
        ("Mistakes and Solutions", "Troubleshooting"), ("Key Takeaways", "Learning Notes"),
        ("Questions", "Quick Note")),
}


def body(template):
    return "".join(f"## {heading}\n\n{FIELD_TYPES[kind]}\n" for heading, kind in template)


def sections(text):
    """Keep headings and exact text ranges, ignoring headings inside fenced blocks."""
    offsets = []
    fence = ""
    offset = 0
    for line in text.splitlines(keepends=True):
        if marker := re.match(r"^[ \t]{0,3}(`{3,}|~{3,})([^\n]*)", line):
            if not fence:
                fence = marker[1]
            elif (marker[1][0] == fence[0] and len(marker[1]) >= len(fence)
                  and not marker[2].strip()):
                fence = ""
        elif not fence and re.match(r"^##[ \t]+[^\s]", line):
            offsets.append((offset, offset + len(line), line.rstrip("\r\n")))
        offset += len(line)
    prefix = text[:offsets[0][0]] if offsets else text
    return prefix, [(heading, text[start:offsets[i + 1][0] if i + 1 < len(offsets) else len(text)])
                    for i, (_, start, heading) in enumerate(offsets)]


def without_empty_sections(text):
    prefix, parts = sections(text)
    empty = {FIELD_TYPES[kind].strip() for kind in FIELD_TYPES
             if kind not in {"task-status", "issue-status"}}
    return prefix + "".join(heading + "\n" + content for heading, content in parts
                            if content.strip() not in empty)


def validate_template(raw):
    model.mapping(raw, {"schema_version", "name", "fields"})
    model.require(type(raw.get("schema_version")) is int and raw["schema_version"] == 1,
                  "Unsupported template schema.")
    name = model.label(raw.get("name"))
    source = raw.get("fields")
    model.require(type(source) is list and len(source) <= 40, "Use up to 40 template sections.")
    result = []
    for field in source:
        model.mapping(field, {"name", "type"})
        heading, kind = model.label(field.get("name")), field.get("type")
        model.require(type(kind) is str and kind in FIELD_TYPES, "Unknown template section type.")
        result.append((heading, kind))
    return name, result


def document(name, template):
    return {"schema_version": 1, "name": name,
            "fields": [{"name": field, "type": kind} for field, kind in template]}
