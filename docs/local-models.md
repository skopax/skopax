# Run Skopax on a local model (Qwen)

Skopax can run every AI use on a model served inside your own network, so no AI request leaves it. This page sets up Qwen as the example; any model with tool calling, served through an OpenAI-compatible API, works the same way. The connection itself is described in [OpenAI-compatible connections](configuration.md#openai-compatible-connections).

## Pick a model

The investigator works only through tools, in long loops with strict rules, so the model must call tools reliably and keep a long context.

The sizes below are rough guidance, not measurements by Skopax; read a few runs before you rely on a model.

- **Card runs, Critical and High cards, Slack answers and chat:** a 32B model or larger, such as `Qwen/Qwen3-32B`, or a large mixture-of-experts model such as `Qwen/Qwen3-235B-A22B`. Models of 7B to 14B often skip steps or call tools wrongly.
- **The topic gate and thread summaries:** a smaller model is usually enough.
- **The guard:** measure the model on your own kept samples before you switch, see [Measure the guard on your own answers](setup.md#measure-the-guard-on-your-own-answers).
- **Context:** card runs can send tens of thousands of tokens. Give the server at least 32768 tokens, 131072 if the model and the hardware allow it.

The advisor model is a feature of the Claude API and is not offered for a local model.

## Serve it

**Keep the model server private.** Anyone who reaches its port can use the model, and Ollama has no login at all. Bind it to the address of the network Skopax uses, never publish the port to the internet, and firewall it so only the Skopax host reaches it. In Docker or Compose, keep it on an internal network with no `ports:` mapping. Put an authenticating reverse proxy in front if other hosts must reach it.

The flags below match the vLLM and Ollama releases at the time of writing; server options change between versions, so check their docs for yours.

### With vLLM

vLLM needs `--enable-auto-tool-choice` and a tool parser that fits the model, for example `hermes` for Qwen2.5 and Qwen3. Qwen3-Coder and newer Qwen releases name their own parser on their model page. Qwen3 thinks before it answers by default; `--reasoning-parser qwen3` keeps that thinking out of the answer text. Set the API key in the `VLLM_API_KEY` environment variable, which vLLM reads, rather than on the command line, where other users of the machine can see it.

    export VLLM_API_KEY="<a long random key>"
    vllm serve Qwen/Qwen3-32B \
      --host 10.0.0.5 --port 8000 \
      --max-model-len 32768 \
      --enable-auto-tool-choice --tool-call-parser hermes \
      --reasoning-parser qwen3

The base URL is then `http://10.0.0.5:8000/v1`, and the key is the value of `VLLM_API_KEY`.

In Docker Compose, next to Skopax, on an internal network and with no published port:

    services:
      qwen:
        image: vllm/vllm-openai:<version>
        command: >
          --model Qwen/Qwen3-32B --max-model-len 32768
          --enable-auto-tool-choice --tool-call-parser hermes
          --reasoning-parser qwen3
        environment:
          VLLM_API_KEY: ${VLLM_API_KEY}
        volumes:
          - hf-cache:/root/.cache/huggingface
        networks:
          - models
        deploy:
          resources:
            reservations:
              devices:
                - capabilities: [gpu]
    networks:
      models:
        internal: true
    volumes:
      hf-cache:

Add the Skopax service to the `models` network as well; it then reaches the model as `http://qwen:8000/v1`. Pin the image to a released version instead of `latest`.

### With Ollama

Ollama calls tools for Qwen without extra flags. Its default context can be far too small for an investigation, and it listens on loopback only. Start it with a larger context, bound to the address Skopax reaches:

    OLLAMA_CONTEXT_LENGTH=32768 OLLAMA_HOST=10.0.0.5:11434 ollama serve
    ollama pull qwen3:32b

The base URL is `http://10.0.0.5:11434/v1`. Ollama needs no key and has no login, so the firewall above is the only thing between the model and anyone else on the network.

## Connect Skopax

1. **Allow private addresses.** A local server has a private or loopback address, which Skopax refuses by default. Turn on Private AI addresses in Settings > AI & Investigator > Providers & keys (`core.allow-private-ai`, or `SKOPAX_ALLOW_PRIVATE_AI=true`). Link-local and cloud metadata addresses stay refused. The switch is for every compatible connection, not just this one: once it is on, an admin can point any connection at a host inside your network, so turn it on only if you trust everyone with the admin role.
2. **Add the connection.** In Settings > AI & Investigator > Providers & keys, open Add compatible connection and fill in:
   - Name: `qwen`
   - Base URL: `http://10.0.0.5:8000/v1` (vLLM) or `http://10.0.0.5:11434/v1` (Ollama)
   - Key: the vLLM key, or empty for Ollama
   - Models, with prices in USD per million tokens: `Qwen/Qwen3-32B` for vLLM, or `qwen3:32b` for Ollama, exactly as the server names it, with an input and an output price of `0`. Set the prices: a model without a price is charged at the highest known rate, so Costs and the daily cap would count spend that never happens.
   - Uses tools: on. Reads images: off, unless you serve a vision model.
3. **Test connection.** The result must read "Answers, uses tools". "Answers, but did not call the tool: not fit for investigations" means the server does not turn the model's tool calls into API tool calls: check the server's tool-call settings in its docs for your version, or try another model.
4. **Pick it per use.** In Who does what, the model is named `qwen/Qwen/Qwen3-32B` (or `qwen/qwen3:32b`): the connection name, a slash, then the model id. Start with one use, such as the topic gate or card runs, read a few runs in History, and move the others over when the answers hold up.

## Measure it as a guard

Before the local model becomes the guard, replay your kept guard samples through it. Nothing is paid to a provider:

    python -m skopax.guardmeasure --samples samples.json \
      --endpoint http://10.0.0.5:8000/v1 --endpoint-model Qwen/Qwen3-32B --allow-private

Compare its false holds and catches with the current guard model before you change it.

## What stays local

With every use on the local connection, the text of runs, chat answers, the gate, the guard and the self-review goes only to that server. Integrations you set up still talk to their own services (Slack, Jira, and the like), and Search by meaning uses the embedding service you deploy. See [Privacy](privacy.md).
