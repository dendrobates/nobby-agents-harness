# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""Request APIs for model services (docs/model-access.md). One file per API.

An API here is the request and response format a model service accepts. A service's
file names its API (`api = openai-chat`); the file here is that name with `_` for `-`. A new
API is a new file in this directory and no other change. Each file has:

    ENV       {'url': NAME, 'key': NAME}: the variables the API's official clients read
    REQUIRED  the request settings the API requires, as a tuple of names
    headers(key) -> {header: value}             the header that carries the key, and the headers every request needs;
                                                the service's file may replace any under [headers]
    ask(url, model, instructions, text, request) -> (address, body)
                                                a minimal request: instructions and text
    answer(reply) -> (text, usage)              the text of a response, and the usage the service
                                                reports: input_tokens, output_tokens,
                                                response_model, finish_reasons, where present
    PROVIDER  gen_ai.provider.name on a span for a request in this API
    operation(path) -> name or None             gen_ai.operation.name for a request path, None for a
                                                path that is no model call (nobby_harness/key_proxy.py)
    USAGE_PATHS  the paths of the usage fields in a response that is one JSON document, for
                 nobby_harness/usage.py: tuples of keys, with usage.ANY for an array's element
    usage_event(doc, found)                     one `data:` event of a streamed response, parsed:
                                                puts the usage fields it has into found, by those paths
    usage_fields(found) -> {name: value}        id, model, finish_reasons, input_tokens (cached
                                                tokens included), output_tokens, cache_read_tokens,
                                                cache_creation_tokens; None for one the response lacks
    check(url) -> address                       a URL for a GET that shows the service is reachable
    models(reply) -> [id]                       the models listed in the response to that GET, for
                                                `nobby model add` to offer; [] when it names none

An API holds no model data: no name, no limit and no price. `request` is the settings the
owner wrote under [request] in the service's file; they are copied into the body unchanged.
"""
