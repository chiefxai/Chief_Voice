# Live Vobiz recording pilot

Use a spare inbound test number. The pilot runs the speech runtime and bridge on this Mac, with a temporary HTTPS tunnel for Vobiz. Keep the Mac awake and the tunnel running through all three calls.

## Local services

From the workspace, install the bridge with `uv sync --project backend --locked`. Speech-to-Speech has its own environment under `data/pilot/speech-env`. If you need to recreate it on Apple Silicon:

```bash
uv venv --python 3.14 data/pilot/speech-env
uv pip install --python data/pilot/speech-env/bin/python 'speech-to-speech==1.1.0'
```

Start Hugging Face Speech-to-Speech in its own terminal:

```bash
HF_HOME="$PWD/data/pilot/hf-cache" NLTK_DATA="$PWD/data/pilot/nltk" \
  data/pilot/speech-env/bin/speech-to-speech serve \
  --host 127.0.0.1 --port 8765 --num_pipelines 1
```

First startup downloads the model weights. Wait for the runtime to listen on port 8765 before dialing.

In a second terminal, start the bundled local Cloudflare client. If this checkout lacks the binary, install Cloudflare's client first.

```bash
data/pilot/bin/cloudflared tunnel --no-autoupdate --protocol http2 \
  --url http://127.0.0.1:8081
```

Copy the HTTPS origin it shows. If the tunnel restarts and assigns a new origin, update the Vobiz application and restart the bridge with that origin.

Save the Auth Token for the Vobiz account that owns the test number using the hidden terminal prompt:

```bash
uv run --project backend python backend/scripts/run_pilot.py --set-vobiz-token
```

The runner saves local secrets under `data/pilot/` with owner-only permissions. It generates separate media and operator tokens. Start the bridge in a third terminal:

```bash
uv run --project backend python backend/scripts/run_pilot.py --origin "$VOBIZ_PILOT_ORIGIN" --mode off
```

Set `VOBIZ_PILOT_ORIGIN` to the temporary HTTPS origin before running this command. One process owns both listeners. Port 8080 has the operator API, and port 8081 allows only the carrier callbacks, media upgrades, and health check.

## Vobiz console

1. In **Phone Numbers** or **DID**, select a spare number enabled for inbound calls. If you need a new number, review its rental and account requirements in the console before provisioning.
2. In **Applications**, create an XML application named **Voice Recording Pilot**. Set its Answer URL to the tunnel origin plus `/vobiz/answer` and its Hangup URL to the same origin plus `/vobiz/hangup`. Set both methods to POST.
3. Assign the spare number to that application. Keep account-level automatic recording off for this test number if it can be controlled separately. Vobiz mode requests a recording through the answer XML and registers `/vobiz/recording-ready` there.
4. Confirm the callbacks send the signature headers documented by Vobiz and the number belongs to the same account as the Auth Token.

## Three-call test

Start with `--mode off`. Dial from a test phone, speak, wait for an agent reply, then hang up. Capture the platform session ID from the local bridge log and the provider call ID from the call detail response. Wait for the hangup callback before stopping the bridge. Restart it at the same origin with `--mode vobiz` and then with `--mode platform`. Keep the tunnel and speech runtime running across mode changes.

- In **off**, expect no recording and check both duration fields.
- In **vobiz**, wait for the signed recording callback and follow the authenticated download redirect. Confirm the provider file plays.
- In **platform**, download the stereo WAV. Speak while the agent is quiet, then wait for a reply. Confirm the left channel has caller audio and the right channel has agent audio.
- Compare `duration_seconds` and `bill_duration_seconds` to the Vobiz call detail record for each call. Carrier values may be equal. Confirm the values come from their respective carrier fields and are independent of recording duration.

The bridge serves call details and recordings on the private listener. See [recording retrieval](README.md#choose-and-retrieve-recordings). The operator token is in `data/pilot/operator.token`.

[Vobiz inbound setup](https://www.vobiz.ai/integrations/pipecat/) · [Vobiz callback signing](https://www.vobiz.ai/docs/concepts/validating-callbacks) · [Hugging Face Speech-to-Speech](https://github.com/huggingface/speech-to-speech) · [Cloudflare Quick Tunnels](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/)
