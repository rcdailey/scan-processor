#!/usr/bin/env python3
"""A stand-in for the Claude Code CLI, speaking its stream-json protocol to the SDK.

It answers the SDK's control requests, then replays one Read of a filed PDF, in the message
shapes Claude Code produced in a live run: the tool call, then its result carrying the file
base64-encoded twice (in the content and in `tool_use_result`), then a final proposal.
"""

import json
import sys

FILE = "/documents/Home/2024-03-15 Riverside Water - Water Bill.pdf"
ENCODED = "JVBERi0xLjcK" * 1000


def send(message: dict[str, object]) -> None:
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def replay() -> None:
    send(
        {
            "type": "assistant",
            "message": {
                "role": "assistant",
                "model": "fake",
                "content": [
                    {
                        "type": "tool_use",
                        "id": "toolu_1",
                        "name": "Read",
                        "input": {"file_path": FILE},
                    }
                ],
            },
            "parent_tool_use_id": None,
            "session_id": "fake",
        }
    )
    document = {"type": "base64", "media_type": "application/pdf", "data": ENCODED}
    send(
        {
            "type": "user",
            "message": {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "toolu_1",
                        "content": [{"type": "document", "source": document}],
                    }
                ],
            },
            "tool_use_result": {"type": "pdf", "file": {"filePath": FILE, "base64": ENCODED}},
            "parent_tool_use_id": None,
            "session_id": "fake",
        }
    )
    send(
        {
            "type": "result",
            "subtype": "success",
            "duration_ms": 1,
            "duration_api_ms": 1,
            "is_error": False,
            "num_turns": 2,
            "session_id": "fake",
            "total_cost_usd": 0,
            "usage": {},
            "result": "",
            "structured_output": {"documents": [], "dropped": [], "notes": []},
        }
    )


def main() -> None:
    for line in sys.stdin:
        message = json.loads(line)
        if message.get("type") == "control_request":
            response = {"subtype": "success", "request_id": message["request_id"], "response": {}}
            if message["request"].get("subtype") == "initialize":
                response["response"] = {"hook_on_failure_supported": True}
            send({"type": "control_response", "response": response})
        elif message.get("type") == "user":
            replay()
            return


if __name__ == "__main__":
    main()
