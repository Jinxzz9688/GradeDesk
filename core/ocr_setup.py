"""Initialize bundled CPU models once during installation, never a paid API."""
def main():
    from rapidocr import RapidOCR
    print('Preparing local OCR models. First installation may need internet.')
    engine=RapidOCR(params={'EngineConfig.onnxruntime.intra_op_num_threads':2,'EngineConfig.onnxruntime.inter_op_num_threads':1})
    print('Local OCR ready. Recognition runs on this computer.')
if __name__=='__main__':main()
