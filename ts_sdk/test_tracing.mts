import Anthropic from '@anthropic-ai/sdk';
import { SpanKind, SpanStatusCode, trace } from '@opentelemetry/api';
import { InMemorySpanExporter, SimpleSpanProcessor } from '@opentelemetry/sdk-trace-base';
import { NodeTracerProvider } from '@opentelemetry/sdk-trace-node';

const BASE_URL = 'http://127.0.0.1:8799';
const API_KEY = 'sk-ant-mock-key';
const MODEL = 'claude-sonnet-4-20250514';

function formatSpan(span: ReturnType<InMemorySpanExporter['getFinishedSpans']>[number]) {
  return {
    scope: {
      name: span.instrumentationScope.name,
      version: span.instrumentationScope.version,
      schemaUrl: span.instrumentationScope.schemaUrl,
    },
    name: span.name,
    kind: SpanKind[span.kind] ?? span.kind,
    status: {
      code: SpanStatusCode[span.status.code] ?? span.status.code,
      message: span.status.message,
    },
    attributes: span.attributes,
  };
}

function createInspectingFetch() {
  const capturedHeaders: Record<string, string>[] = [];
  const customFetch: typeof fetch = async (input, init) => {
    const hdrs = new Headers(init?.headers);
    const obj: Record<string, string> = {};
    hdrs.forEach((v, k) => {
      obj[k] = v;
    });
    capturedHeaders.push(obj);
    return fetch(input, init);
  };
  return { customFetch, capturedHeaders };
}

async function main() {
  console.log('=== 实验 1: 未注册 TracerProvider 时的默认行为与副作用检查 ===');
  {
    delete process.env['ANTHROPIC_OPEN_TELEMETRY'];
    const { customFetch, capturedHeaders } = createInspectingFetch();
    const client = new Anthropic({
      apiKey: API_KEY,
      baseURL: BASE_URL,
      fetch: customFetch,
    });
    const msg = await client.messages.create(
      {
        model: MODEL,
        max_tokens: 128,
        messages: [{ role: 'user', content: 'hi' }],
      },
      { headers: { 'x-tracecheck-scenario': 'cache_read' } },
    );
    const reqHeaders = capturedHeaders[0] ?? {};
    const traceHeaders = Object.keys(reqHeaders).filter((k) =>
      ['traceparent', 'tracestate', 'baggage'].includes(k.toLowerCase()),
    );
    console.log('openTelemetry resolved options:', JSON.stringify(client.openTelemetry));
    console.log('response.id:', msg.id);
    console.log('response.usage:', JSON.stringify(msg.usage));
    console.log('injected trace headers when no provider:', traceHeaders);
  }

  console.log('\n=== 注册全局 NodeTracerProvider + InMemorySpanExporter ===');
  const exporter = new InMemorySpanExporter();
  const provider = new NodeTracerProvider({
    spanProcessors: [new SimpleSpanProcessor(exporter)],
  });
  // 全局注册 TracerProvider（同时也会注册默认 propagator 与 context manager）
  provider.register();

  console.log('\n=== 实验 2: 全局注册 TracerProvider 后，非流式 messages.create (cache_read) ===');
  {
    exporter.reset();
    const { customFetch, capturedHeaders } = createInspectingFetch();
    const client = new Anthropic({
      apiKey: API_KEY,
      baseURL: BASE_URL,
      fetch: customFetch,
    });
    const msg = await client.messages.create(
      {
        model: MODEL,
        max_tokens: 128,
        messages: [{ role: 'user', content: 'hi' }],
      },
      { headers: { 'x-tracecheck-scenario': 'cache_read' } },
    );
    const spans = exporter.getFinishedSpans();
    const reqHeaders = capturedHeaders[0] ?? {};
    console.log('response.usage:', JSON.stringify(msg.usage));
    console.log('injected traceparent header:', reqHeaders['traceparent'] ?? null);
    console.log('exported spans count:', spans.length);
    for (const s of spans) {
      console.log(JSON.stringify(formatSpan(s), null, 2));
    }
  }

  console.log('\n=== 实验 3a: 设置环境变量 ANTHROPIC_OPEN_TELEMETRY=false ===');
  {
    exporter.reset();
    process.env['ANTHROPIC_OPEN_TELEMETRY'] = 'false';
    const { customFetch, capturedHeaders } = createInspectingFetch();
    const client = new Anthropic({
      apiKey: API_KEY,
      baseURL: BASE_URL,
      fetch: customFetch,
    });
    await client.messages.create(
      {
        model: MODEL,
        max_tokens: 128,
        messages: [{ role: 'user', content: 'hi' }],
      },
      { headers: { 'x-tracecheck-scenario': 'cache_read' } },
    );
    const spans = exporter.getFinishedSpans();
    const reqHeaders = capturedHeaders[0] ?? {};
    console.log('openTelemetry resolved options:', JSON.stringify(client.openTelemetry));
    console.log('injected traceparent header:', reqHeaders['traceparent'] ?? null);
    console.log('exported spans count:', spans.length);
    delete process.env['ANTHROPIC_OPEN_TELEMETRY'];
  }

  console.log('\n=== 实验 3b: 通过构造函数选项 openTelemetry: false ===');
  {
    exporter.reset();
    const { customFetch, capturedHeaders } = createInspectingFetch();
    const client = new Anthropic({
      apiKey: API_KEY,
      baseURL: BASE_URL,
      fetch: customFetch,
      openTelemetry: false,
    });
    await client.messages.create(
      {
        model: MODEL,
        max_tokens: 128,
        messages: [{ role: 'user', content: 'hi' }],
      },
      { headers: { 'x-tracecheck-scenario': 'cache_read' } },
    );
    const spans = exporter.getFinishedSpans();
    const reqHeaders = capturedHeaders[0] ?? {};
    console.log('openTelemetry resolved options:', JSON.stringify(client.openTelemetry));
    console.log('injected traceparent header:', reqHeaders['traceparent'] ?? null);
    console.log('exported spans count:', spans.length);
  }

  console.log('\n=== 实验 4: 流式调用 stream: true (cache_read + x-tracecheck-delta-style: cumulative) ===');
  {
    exporter.reset();
    const client = new Anthropic({
      apiKey: API_KEY,
      baseURL: BASE_URL,
    });
    const stream = await client.messages.create(
      {
        model: MODEL,
        max_tokens: 128,
        messages: [{ role: 'user', content: 'hi' }],
        stream: true,
      },
      {
        headers: {
          'x-tracecheck-scenario': 'cache_read',
          'x-tracecheck-delta-style': 'cumulative',
        },
      },
    );
    const eventTypes: string[] = [];
    for await (const event of stream) {
      eventTypes.push(event.type);
    }
    const spans = exporter.getFinishedSpans();
    console.log('stream event types:', eventTypes);
    console.log('exported spans count:', spans.length);
    for (const s of spans) {
      console.log(JSON.stringify(formatSpan(s), null, 2));
    }
  }

  console.log('\n=== 实验 5 (附加): thinking & cache_write_mixed 场景额外 token 字段验证 ===');
  {
    const client = new Anthropic({ apiKey: API_KEY, baseURL: BASE_URL });
    for (const scenario of ['thinking', 'cache_write_mixed'] as const) {
      exporter.reset();
      await client.messages.create(
        {
          model: MODEL,
          max_tokens: 1024,
          messages: [{ role: 'user', content: 'hi' }],
        },
        { headers: { 'x-tracecheck-scenario': scenario } },
      );
      const spans = exporter.getFinishedSpans();
      console.log(`\n-- scenario: ${scenario} (spans=${spans.length}) --`);
      for (const s of spans) {
        const tokenAttrs = Object.fromEntries(
          Object.entries(s.attributes).filter(([k]) => k.includes('usage') || k.includes('token')),
        );
        console.log('token attributes:', JSON.stringify(tokenAttrs, null, 2));
      }
    }
  }

  // 同时验证只调用 trace.setGlobalTracerProvider（不调用 provider.register() 注册 propagator）的行为是否一致
  await provider.shutdown();
  trace.disable();
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
