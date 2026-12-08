# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""Request forms for model services (docs/model-access.md). One file per form.

A form is the request and response format of a model service's API. A service's
file names its form (`form = openai-chat`); the file here is that name with `_` for `-`. A new
form is a new file in this directory and no other change. Each file has:

    ENV       {'url': NAME, 'key': NAME}: the variables the form's official clients read
    REQUIRED  the request settings the form requires, as a tuple of names
    headers(key) -> {header: value}             the header that carries the key, and the headers every request needs;
                                                the service's file may replace any under [headers]
    ask(url, model, instructions, text, request) -> (address, body)
                                                a minimal request: instructions and text
    answer(reply) -> (text, usage)              the text of a response, and the usage the service
                                                reports: input_tokens, output_tokens,
                                                response_model, finish_reasons, where present
    check(url) -> address                       a URL for a GET that shows the service is reachable
    models(reply) -> [id]                       the models listed in the response to that GET, for
                                                `nobby model add` to offer; [] when it names none

A form holds no model data: no name, no limit and no price. `request` is the settings the
owner wrote under [request] in the service's file; they are copied into the body unchanged.
"""
