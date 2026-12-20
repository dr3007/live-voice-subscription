"""Put the active agent's identity first in live-voice instructions.

Hermes sends its generic "You are Hermes" voice persona first and the active
profile's identity ("[Active agent identity] ... named \"Iris\"") last. The
subscription voice models also carry their own built-in persona, so a name at
the end of ~4 KB of rules gets lost: the voice introduced itself as ChatGPT and
did not answer to its name. This moves the identity block to the top and states
the name plainly. Text is only reordered and prefixed; no rule is removed.
"""
import re

MARKER = "[Active agent identity]"
_NAME = re.compile(r'named "([^"\n]{1,40})"')


def agent_name(instructions):
    if not isinstance(instructions, str) or MARKER not in instructions:
        return None
    match = _NAME.search(instructions, instructions.index(MARKER))
    return match.group(1).strip() if match else None


def identity_first(instructions):
    name = agent_name(instructions)
    if not name:
        return instructions
    start = instructions.index(MARKER)
    end = instructions.find("\n\n[", start + len(MARKER))
    end = len(instructions) if end < 0 else end
    block = instructions[start:end].strip()
    rest = (instructions[:start] + instructions[end:]).strip()
    lead = (f'Your name is {name}. You are {name}, not ChatGPT, Grok, Hermes or a generic assistant. '
            f'Introduce yourself as {name}. When the user says "{name}", they are talking to you. '
            f'Where the rules below say "Hermes", they mean the backend agent you hand tasks to.')
    return "\n\n".join(part for part in (lead, block, rest) if part)


# Hermes's generic Live-API persona and delegation script. The subscription model already
# has its own delegation prompt; feeding it this script as commentary made it greet
# unprompted and delegate "who are you?" (measured 2026-12-20). Everything else is kept:
# identity, backchannel/interruption/one-voice/result policies and user or surface extras.
_GENERIC = ("You are Hermes, a calm", "Delegation policy:", "Hand every question",
            "Handle only the conversation", "While Hermes works:")


def subscription_context(instructions):
    text = identity_first(instructions)
    if not agent_name(text):
        return text
    parts = [part for part in text.split("\n\n") if not part.lstrip().startswith(_GENERIC)]
    return "\n\n".join(parts)
