"""Prompt customization must bypass MLX's delegating public setter."""

from repo2demo.llm_worker import _disable_thinking


def test_nonthinking_render_keeps_bound_wrapper_and_inner_template_untouched():
    calls = []

    class Inner:
        def apply_chat_template(self, messages, **kwargs):
            calls.append((messages, kwargs))
            return "open think" if kwargs["enable_thinking"] else "closed think"

    class DelegatingWrapper:
        def __init__(self, inner):
            self._inner = inner

        def __setattr__(self, name, value):
            if name.startswith("_"):
                object.__setattr__(self, name, value)
            else:
                setattr(self._inner, name, value)

        def apply_chat_template(self, messages, **kwargs):
            kwargs.setdefault("enable_thinking", True)
            return self._inner.apply_chat_template(messages, **kwargs)

    inner = Inner()
    wrapper = DelegatingWrapper(inner)
    original_inner_template = inner.apply_chat_template
    messages = [{"role": "user", "content": "Return JSON"}]
    options = {"tokenize": False, "add_generation_prompt": True}
    assert wrapper.apply_chat_template(messages, **options) == "open think"
    _disable_thinking(wrapper)
    assert wrapper.apply_chat_template(messages, **options) == "closed think"
    assert inner.apply_chat_template == original_inner_template
    assert calls[-1] == (messages, options | {"enable_thinking": False})
    assert calls[-1][0] is messages
