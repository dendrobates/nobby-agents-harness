# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""Request forms for model services (docs/model-access.md). One file per form.

A form is the shape of a request a model service takes and of the reply it gives. A service's
file names its form (`form = openai-chat`); the file here is that name with `_` for `-`. A new
form is a new file in this folder and no other change. Each file has:

    ENV       {'url': NAME, 'key': NAME}: the variables the form's official clients read
    REQUIRED  the request settings the form itself cannot do without, as a tuple of names
    headers(key) -> {header: value}             what carries the key, and what every request needs;
                                                the service's file may replace any under [headers]
    ask(url, model, instructions, text, request) -> (address, body)
                                                the plainest request: instructions and text in
    answer(reply) -> (text, usage)              the text out of a reply, and what the service
                                                reports of its use: input_tokens, output_tokens,
                                                response_model, finish_reasons, where it gives them
    check(url) -> address                       an address a GET may ask, to see the service is there
    models(reply) -> [id]                       the models named in the reply to that GET, for
                                                `nobby-model setup` to offer; [] when it names none

A form knows no model: no name, no limit and no price. `request` is the settings the
administrator wrote under [request] in the service's file; they go into the body as they are.
"""
