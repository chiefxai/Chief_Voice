const stageModelNames: Record<string, Record<string, string>> = {
  sherpa: {
    'indicconformer-ta-ctc-int8': 'IndicConformer Tamil · INT8',
    'parakeet-tdt-ctc-110m-en-int8': 'Parakeet English · 110M INT8',
  },
};

export function stageModelLabel(provider: string, model: string): string {
  return stageModelNames[provider]?.[model] || model;
}
