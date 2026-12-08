"""Passive native-interface checks; no connections, credentials or model calls."""
from dataclasses import fields
import inspect


def contract_errors(base, receiver, event, voice_mixin):
    errors = []
    # Bind the exact call shapes used by the extension without invoking native code.
    calls = (
        ('join_voice_channel', True, (None, None), {'text_channel_id': 1, 'source': {}}),
        ('leave_voice_channel', True, (None, 1), {}),
        ('disconnect', True, (None,), {}),
        ('handle_message', True, (None, None), {}),
        ('on_processing_complete', True, (None, None, None), {}),
        ('set_message_handler', False, (None, None), {}),
        ('_is_allowed_user', False, (None, '1'), {'guild': None, 'is_dm': False}),
        ('_reset_voice_timeout', False, (None, 1), {}),
        ('_should_auto_tts_for_chat', False, (None, '1'), {}),
        ('_streaming_tts_turn_completed', False, (None, 'session'), {}),
        ('play_in_voice_channel', True, (None, 1, 'unused'), {}),
        ('send', True, (None, '1', 'unused'), {}),
    )
    for name, asynchronous, args, kwargs in calls:
        try:
            fn = getattr(base, name)
            if inspect.iscoroutinefunction(fn) != asynchronous:
                raise TypeError()
            inspect.signature(fn).bind(*args, **kwargs)
        except (AttributeError, TypeError, ValueError):
            errors.append('adapter.' + name)
    try:
        fn = voice_mixin._handle_voice_channel_input
        if not inspect.iscoroutinefunction(fn):
            raise TypeError()
        inspect.signature(fn).bind(None, 1, 2, 'unused', adapter=None)
    except (AttributeError, TypeError, ValueError):
        errors.append('gateway.voice_input')
    try:
        definitions = {f.name: f for f in fields(event)}
        for name, default in (('internal', False), ('allow_gateway_control', True),
                              ('_gateway_accepted', False)):
            if definitions[name].default is not default:
                raise TypeError()
        if definitions['_gateway_accepted'].init or 'channel_context' not in definitions:
            raise TypeError()
    except (KeyError, TypeError):
        errors.append('event.authorization_fields')
    if getattr(receiver, 'SAMPLE_RATE', None) != 48000 or getattr(receiver, 'CHANNELS', None) != 2:
        errors.append('receiver.pcm_format')
    return tuple(errors)


def verify_receiver(receiver):
    """Check the real native receiver before spawning any live transport worker."""
    for name in ('_buffers', '_ssrc_to_user', '_last_packet_time'):
        if not isinstance(getattr(receiver, name, None), dict):
            raise RuntimeError('native_discord_receiver_incompatible:' + name)
    lock = getattr(receiver, '_lock', None)
    if not hasattr(lock, '__enter__') or not isinstance(getattr(receiver, '_running', None), bool):
        raise RuntimeError('native_discord_receiver_incompatible:lock_or_lifecycle')
