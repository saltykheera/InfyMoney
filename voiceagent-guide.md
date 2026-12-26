---

title: Build a voice agent with Sarvam and Pipecat
sidebar-title: Pipecat
description: >-
Step-by-step guide to a real-time Pipecat voice bot on Sarvam speech and voice
models, with multilingual calls in 11 languages (10 Indian and English).
slug: api/integration/build-voice-agent-with-pipecat
canonical-url: [https://docs.sarvam.ai/api/integration/build-voice-agent-with-pipecat](https://docs.sarvam.ai/api/integration/build-voice-agent-with-pipecat)
og:title: Build Your First Voice Agent using Pipecat
og:description: >-
Step-by-step guide to build a real-time voice agent using Pipecat and Sarvam
AI. Support for 11 languages (10 Indian + English), natural voices, and
multilingual conversations.
og:type: article
og:site_name: Sarvam AI Developer Documentation
og:image:
type: fileId
value: file:images/sarvam_og_image.jpg
og:image:width: 1200
og:image:height: 675
twitter:card: summary_large_image
twitter:title: Build Your First Voice Agent using Pipecat
twitter:description: >-
Step-by-step guide to build a real-time voice agent using Pipecat and Sarvam
AI. Support for 11 languages (10 Indian + English), natural voices, and
multilingual conversations.
twitter:image:
type: fileId
value: file:images/sarvam_og_image.jpg
twitter:site: '@SarvamAI'
-------------------------

<Tip>
  Want a production voice agent without assembling the stack yourself? [Sarvam Voice Agents](/voice-agents/why-voice-agents) is a managed platform with speech recognition, reasoning, Indian-language voices, telephony, testing, and analytics included, from ₹3 per minute. This guide shows how to build your own pipeline on the APIs instead.
</Tip>

## Overview

This guide demonstrates how to build a **real-time voice agent** that can listen, understand, and respond naturally using **Pipecat** for real-time communication and **Sarvam AI** for speech processing. Perfect for building voice assistants, customer support bots, and conversational AI applications for Indian languages.

<Tip>
  Use the [Sarvam voice-agents skill](https://github.com/sarvamai/skills/tree/main/voice-agents) to generate correct Pipecat integration code from your AI coding assistant:

  ```bash
  npx skills add sarvamai/skills --skill voice-agents
  ```

  See [Agent Skills](/api/developer-tools/agent-skills) for the full list.
</Tip>

## What you'll build

A voice agent that can:

* Listen to users speaking (in multiple Indian languages!)
* Understand and process their requests
* Respond back in natural-sounding voices

## Quick overview

1. Get API keys (Sarvam)
2. Install packages: `pip install "pipecat-ai[daily,sarvam,runner]>=1.14" python-dotenv`
3. Create `.env` file with your API keys
4. Write \~80 lines of Python code
5. Run with appropriate transport

---

## Quick start

### 1. Prerequisites

* Python 3.11 or higher (required by `pipecat-ai`)
* API keys from:
  * [Sarvam AI](https://indus.sarvam.ai/key-management?ref=docs) (get API key from dashboard)

### 2. Install dependencies

<Tabs>
  <Tab title="macOS/Linux">
    ```bash
    pip install "pipecat-ai[daily,sarvam,runner]>=1.14" python-dotenv loguru
    ```
  </Tab>

  <Tab title="Windows">
    ```bash
    pip install "pipecat-ai[daily,sarvam,runner]>=1.14" python-dotenv loguru
    ```
  </Tab>
</Tabs>

### 3. Create environment file

Create a file named `.env` in your project folder and add your API keys:

```env
SARVAM_API_KEY=sk_xxxxxxxxxxxxxxxxxxxxxxxx
```

Replace the values with your actual API keys.

### 4. Write your agent

Create `agent.py`:

```python
import os
from dotenv import load_dotenv
from loguru import logger
from pipecat.frames.frames import LLMRunFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
)
from pipecat.runner.types import RunnerArguments
from pipecat.runner.utils import create_transport
from pipecat.services.sarvam.stt import SarvamRealtimeSTTService
from pipecat.services.sarvam.tts import SarvamTTSService
from pipecat.services.sarvam.llm import SarvamLLMService
from pipecat.transports.base_transport import TransportParams
from pipecat.transports.daily.transport import DailyParams
from pipecat.workers.runner import WorkerRunner

load_dotenv(override=True)

async def bot(runner_args: RunnerArguments):
    """Main bot entry point."""
    
    # Create transport (supports both Daily and WebRTC)
    transport = await create_transport(
        runner_args,
        {
            "daily": lambda: DailyParams(audio_in_enabled=True, audio_out_enabled=True),
            "webrtc": lambda: TransportParams(
                audio_in_enabled=True, audio_out_enabled=True
            ),
        },
    )

    # Initialize AI services
    stt = SarvamRealtimeSTTService(
        api_key=os.getenv("SARVAM_API_KEY"),
        settings=SarvamRealtimeSTTService.Settings(
            model="saaras:v4",
            language=None,  # None = detect the language per utterance
            stream_type="fast",  # partial transcripts every 500 ms
        ),
    )
    tts = SarvamTTSService(
        api_key=os.getenv("SARVAM_API_KEY"),
        settings=SarvamTTSService.Settings(
            model="bulbul:v4-flash",  # latest; omit model in raw API → bulbul:v3
            voice="simran_en_customer",  # v4 persona ID — see Voices guide
            language="en-IN",
        ),
    )
    llm = SarvamLLMService(
        api_key=os.getenv("SARVAM_API_KEY"),
        settings=SarvamLLMService.Settings(model="sarvam-105b"),
    )

    # Set up conversation context
    messages = [
        {
            "role": "system",
            "content": "You are a friendly AI assistant. Keep your responses brief and conversational.",
        },
    ]
    context = LLMContext(messages)
    context_aggregator = LLMContextAggregatorPair(context)

    # Build pipeline
    pipeline = Pipeline(
        [
            transport.input(),
            stt,
            context_aggregator.user(),
            llm,
            tts,
            transport.output(),
            context_aggregator.assistant(),
        ]
    )

    worker = PipelineWorker(pipeline)
    runner = WorkerRunner(handle_sigint=runner_args.handle_sigint)
    await runner.add_workers(worker)

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info("Client connected")
        messages.append(
            {"role": "system", "content": "Say hello and briefly introduce yourself."}
        )
        await worker.queue_frames([LLMRunFrame()])

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("Client disconnected")
        await runner.cancel()

    await runner.run()

if __name__ == "__main__":
    from pipecat.runner.run import main
    main()
```

### 5. Run your agent

For Daily transport:

```bash
python agent.py
```

The agent will create a Daily room and provide you with a URL to join.

### 6. Test your agent

Open the provided Daily room URL in your browser and start speaking. Your voice agent will listen and respond!

---

## Customization examples

### Example 1: Hindi voice agent

```python
# Initialize AI services with Hindi support
stt = SarvamRealtimeSTTService(
    api_key=os.getenv("SARVAM_API_KEY"),
    settings=SarvamRealtimeSTTService.Settings(
        model="saaras:v4",
        language="hi-IN",  # Hindi
        mode="transcribe",
        stream_type="fast",  # partial transcripts every 500 ms
    ),
)

tts = SarvamTTSService(
    api_key=os.getenv("SARVAM_API_KEY"),
    settings=SarvamTTSService.Settings(
        model="bulbul:v4-flash",
        language="hi-IN",
        voice="ishita_hi_devotional",  # v4 persona; v3 short names need model="bulbul:v3"
    ),
)

llm = SarvamLLMService(
    api_key=os.getenv("SARVAM_API_KEY"),
    settings=SarvamLLMService.Settings(model="sarvam-105b"),
)
```

### Example 2: Tamil voice agent

```python
stt = SarvamRealtimeSTTService(
    api_key=os.getenv("SARVAM_API_KEY"),
    settings=SarvamRealtimeSTTService.Settings(
        model="saaras:v4",
        language="ta-IN",
        mode="transcribe",
        stream_type="fast",  # partial transcripts every 500 ms
    ),
)

tts = SarvamTTSService(
    api_key=os.getenv("SARVAM_API_KEY"),
    settings=SarvamTTSService.Settings(
        model="bulbul:v4-flash",
        language="ta-IN",
        voice="gokul_ta_narration",
    ),
)

llm = SarvamLLMService(
    api_key=os.getenv("SARVAM_API_KEY"),
    settings=SarvamLLMService.Settings(model="sarvam-105b"),
)
```

### Example 3: Multilingual agent (auto-detect)

```python
# Auto-detect the user's language
stt = SarvamRealtimeSTTService(
    api_key=os.getenv("SARVAM_API_KEY"),
    settings=SarvamRealtimeSTTService.Settings(
        model="saaras:v4",
        language=None,  # None = detect the language per utterance
        mode="transcribe",
        stream_type="fast",  # partial transcripts every 500 ms
    ),
)

tts = SarvamTTSService(
    api_key=os.getenv("SARVAM_API_KEY"),
    settings=SarvamTTSService.Settings(
        model="bulbul:v4-flash",
        language="en-IN",
        voice="simran_en_customer",
    ),
)

llm = SarvamLLMService(
    api_key=os.getenv("SARVAM_API_KEY"),
    settings=SarvamLLMService.Settings(model="sarvam-105b"),
)
```

### Example 4: Speech-to-English agent (Saaras)

**Difference**: `mode="transcribe"` converts speech to text in the same language, while `mode="translate"` translates speech directly to English text. Use translate mode when the user speaks Indian languages but you want to process/respond in English.

```python
# User speaks Hindi → Saaras converts to English → LLM processes → Responds in English

stt = SarvamRealtimeSTTService(
    api_key=os.getenv("SARVAM_API_KEY"),
    settings=SarvamRealtimeSTTService.Settings(
        model="saaras:v4",
        language=None,  # None = detect the language per utterance
        mode="translate",  # Speech-to-English translation
        stream_type="fast",  # partial transcripts every 500 ms
    ),
)

tts = SarvamTTSService(
    api_key=os.getenv("SARVAM_API_KEY"),
    settings=SarvamTTSService.Settings(
        model="bulbul:v4-flash",
        language="en-IN",
        voice="shubh_en_narration",
    ),
)

llm = SarvamLLMService(
    api_key=os.getenv("SARVAM_API_KEY"),
    settings=SarvamLLMService.Settings(model="sarvam-105b"),
)
```

**Note:** Saaras automatically detects the source language (Hindi, Tamil, etc.) and translates spoken content directly to English text, making Indian language speech comprehensible to English-based LLMs.

---

## Available options

### Language codes

| Language               | Code                             |
| ---------------------- | -------------------------------- |
| English (India)        | `en-IN`                          |
| Hindi                  | `hi-IN`                          |
| Bengali                | `bn-IN`                          |
| Tamil                  | `ta-IN`                          |
| Telugu                 | `te-IN`                          |
| Gujarati               | `gu-IN`                          |
| Kannada                | `kn-IN`                          |
| Malayalam              | `ml-IN`                          |
| Marathi                | `mr-IN`                          |
| Punjabi                | `pa-IN`                          |
| Odia                   | `or-IN` for STT, `od-IN` for TTS |
| Auto-detect (STT only) | `None`                           |

### TTS model and voices

**Recommended:** `model="bulbul:v4-flash"` (latest, needs `pipecat-ai` 1.13.0 or later) with a persona ID in `Settings.voice` (for example `simran_en_customer`, `ishita_hi_devotional`). Browse the [Bulbul v4 Flash catalog](/api/api-guides-tutorials/text-to-speech/voices#bulbul-v4-flash-voices). If you omit `model`, Pipecat uses `bulbul:v3`; if you pick v4 Flash and omit `voice`, it uses `shubh_en_narration_gentle`.

**Bulbul v3:** use `model="bulbul:v3"` with short names such as `shubh`, `priya`, `anand` — see [Voices](/api/api-guides-tutorials/text-to-speech/voices) for the full v3 list.

<Note>
  On current Pipecat versions, `language` and `voice` belong in `SarvamTTSService.Settings`. Passed as bare constructor kwargs, they are ignored with a warning in the log, so the agent falls back to the default voice. See the [Pipecat Production Guide](/api/integration/pipecat-production-guide) for latency tuning.
</Note>

### TTS additional parameters

```python
tts = SarvamTTSService(
    api_key=os.getenv("SARVAM_API_KEY"),
    settings=SarvamTTSService.Settings(
        model="bulbul:v4-flash",
        language="en-IN",
        voice="simran_en_customer",
        pace=1.0,  # 0.5–2.0
        pitch=0.0,  # -0.5–0.5 (v4 Flash)
        loudness=1.0,  # 0.1–2.5 (v4 Flash)
        min_buffer_size=30,  # the minimum Sarvam accepts; lower = faster first audio (default 50)
    ),
    sample_rate=24000,  # match transport; streaming supports up to 24000 Hz
)
```

`temperature` (0.01–1.0) is a `bulbul:v3` control. `bulbul:v4-flash` ignores it, so you can leave it out. Pipecat still sends it when you set it, and `SarvamHttpTTSService` always sends it (0.6 when unset).

---

## Understanding the pipeline

Pipecat uses a **pipeline architecture** where data flows through a series of processors:

```
User Audio → STT → Context Aggregator → LLM → TTS → Audio Output
```

1. **Transport Input**: Receives audio from the user
2. **STT (speech-to-text)**: Converts audio to text using Sarvam's Saaras
3. **Context Aggregator (User)**: Adds user message to conversation context
4. **LLM**: Generates response using Sarvam
5. **TTS (text-to-speech)**: Converts response to audio using Sarvam's Bulbul v4 Flash
6. **Transport Output**: Sends audio back to the user
7. **Context Aggregator (Assistant)**: Saves assistant's response to context

---

## Pro tips

* Use `language=None` to automatically detect the language. Great for multilingual scenarios!
* Sarvam's models understand code-mixing - your agent can naturally handle Hinglish, Tanglish, and other mixed languages.
* Adjust `pace` to customize the voice delivery speed.
* Use `sarvam-105b` for the LLM step.

---

## Troubleshooting

**API key errors**: Check that all keys are in your `.env` file and the file is in the same directory as your script.

**Module not found**: Run the installation command again based on your operating system (see Step 2 above).

**Poor transcription**: Try `language=None` for auto-detection, or specify the correct language code (`en-IN`, `hi-IN`, etc.).

**Connection issues**: Ensure you have a stable internet connection and the transport is properly configured.

---

## Going to production?

This guide gets a demo agent talking. Before you ship it, see the [Pipecat Production Guide](/api/integration/pipecat-production-guide) for the defaults you need to change: turn-taking strategies, latency budgets, barge-in tuning, turning off LLM reasoning for voice, reliability, and a full caveats checklist verified against the Sarvam Pipecat plugin source.

---

## Additional resources

* [Sarvam AI Documentation](https://docs.sarvam.ai)
* [Pipecat Documentation](https://docs.pipecat.ai)
* [Pipecat Sarvam LLM Service](https://docs.pipecat.ai/api-reference/server/services/llm/sarvam)
* [Pipecat GitHub Repository](https://github.com/pipecat-ai/pipecat)
* [Daily.co Documentation](https://docs.daily.co)

---

## Need help?

* Sarvam Support: [support@sarvam.ai](mailto:support@sarvam.ai)
* Community: [Join the Discord Community](https://discord.com/invite/5rAsykttcs)

---

**Happy Building!**
