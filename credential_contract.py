"""Select explicit read-only resolver controls before touching credentials."""
import inspect


def resolve_read_only(resolver):
    signature = inspect.signature(resolver)
    parameters = signature.parameters
    keyword_kinds = (inspect.Parameter.POSITIONAL_OR_KEYWORD,
                     inspect.Parameter.KEYWORD_ONLY)
    for name in ("read_only", "refresh_if_expiring"):
        if name not in parameters or parameters[name].kind not in keyword_kinds:
            raise ValueError("subscription_credential_contract_incompatible")
    kwargs = {"read_only": True, "refresh_if_expiring": False}
    # Older Hermes exposed a separate strict flag. Current Hermes folds its
    # no-adoption/no-refresh/no-write behavior into read_only. Do not retry a
    # credential call on TypeError: that could mask an error inside the resolver.
    if "strict_read_only" in parameters:
        kwargs["strict_read_only"] = True
    try:
        signature.bind(**kwargs)
    except TypeError:
        raise ValueError("subscription_credential_contract_incompatible") from None
    return resolver(**kwargs)
