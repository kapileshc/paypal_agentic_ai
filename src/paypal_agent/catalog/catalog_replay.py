"""Rehearse routing across every imported operation using saved response contracts."""
import json
import re
from pathlib import Path

from paypal_agent.orchestration.model_workflow import Capability
from paypal_agent.catalog.registry import Tool


def bindings(catalog):
    examples = json.loads(Path("catalog/response_shapes.json").read_bytes())
    def bind(op):
        example = examples[op["name"]]
        source = op["sources"][0]["location"]
        identifiers = list(dict.fromkeys(op["path_parameters"] + re.findall(r"\{\{([a-z0-9_]+)\}\}", op["path"])))
        schema = {"type":"object", "properties":{key:{"type":"string","pattern":"^[a-zA-Z0-9_-]{1,128}$"}
                                                for key in identifiers}, "additionalProperties":False}
        def replay(args, question, available):
            path = op["path"]
            missing = []
            for key in identifiers:
                value = args.get(key)
                if value and value in re.findall(r"[\w-]+",question):
                    path = path.replace(":"+key,value).replace("{{"+key+"}}",value)
                else:
                    missing.append(key)
            lines = [f"{op['method']} {path}"]
            if missing:
                lines.append("Path inputs still needed: " + ", ".join(missing))
            query = op["sources"][0]["query_parameters"]
            if query:
                lines.append("Query fields in the collection: " + ", ".join(query))
            if example.get("body_fields"):
                lines.append("Example body fields: " + ", ".join(example["body_fields"]))
            fields = ", ".join(example["fields"]) or "(empty or non-object body)"
            lines.append(f"Saved example: HTTP {example['status']}. Response fields: {fields}.")
            return {"status":"completed", "source":"Postman rehearsal (no provider call)", "message":"\n".join(lines)}
        return Capability(Tool("replay."+op["name"],source[-1]+" ("+source[0]+")",
                               frozenset({"replay:read"})),
                          schema,replay,finish_turn=True)
    return [bind(op) for op in catalog]
