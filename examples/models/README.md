# Example model services

A model service is one file in `/etc/nobby-agents/models/`. These three are the templates
`sudo nobby-model setup` offers; the package installs them in
`/usr/share/nobby-agents-harness/models`. They can also be copied and edited by hand.
`docs/model-access.md` says what each line means.

| File | Service | Tried against the real service |
|---|---|---|
| `local.conf` | a model server on this machine, chat completions form | yes, one server on one machine; see `docs/model-access.md` |
| `openai.conf` | OpenAI's API | no |
| `anthropic.conf` | Anthropic's API | no |

No file here names a model: each has `model = CHANGE-ME`, and the model is yours to choose from
the service's own list. A service that speaks the chat completions form at another address is
`openai.conf` with another `url`.

After copying one:

    sudo nobby-model list
    sudo nobby-model ask <name> "hello"

`sudo` because a key is a private item and only root reads the store. A service without a key
needs none.
