# Model notices

This image includes two public INT8 NeMo CTC exports of AI4Bharat IndicConformer:

- Tamil: <https://huggingface.co/csndhanasekar/sherpa-onnx-indicconformer-ta-int8> (MIT; based on AI4Bharat IndicConformer)
- English: <https://huggingface.co/VocaHQ/sherpa-onnx-nemo-parakeet-tdt-ctc-110m-en-int8> (CC BY 4.0; based on NVIDIA Parakeet TDT-CTC 110M, <https://huggingface.co/nvidia/parakeet-tdt_ctc-110m>)

The English model export is dynamically quantized to INT8. The original model
is licensed under [Creative Commons Attribution 4.0 International](https://creativecommons.org/licenses/by/4.0/);
retain the attribution and license terms when redistributing it. The English
model card reports 132 MB and uses sherpa-onnx's NeMo CTC recognizer.

The model cards identify the model weights as MIT licensed. The exports are served
through Sherpa ONNX, which is maintained at <https://github.com/k2-fsa/sherpa-onnx>.
Review the upstream model cards and Sherpa ONNX license when redistributing this
image or its weights.
