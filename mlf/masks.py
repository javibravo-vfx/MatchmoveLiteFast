"""Local DETR panoptic foreground exclusion. White pixels are valid for COLMAP."""
from pathlib import Path
import numpy as np
from PIL import Image, ImageFilter

# COCO panoptic IDs: people, vehicles and animals (not motion estimation).
EXCLUDED=frozenset((*range(1,10),*range(16,26)))
MEAN=np.array([.485,.456,.406],dtype=np.float32)
STD=np.array([.229,.224,.225],dtype=np.float32)

def mask_from_predictions(logits,masks,size,boxes=None,threshold=.55):
    scores=np.exp(logits-logits.max(axis=-1,keepdims=True))
    scores/=scores.sum(axis=-1,keepdims=True)
    labels=scores.argmax(axis=-1)
    keep=np.flatnonzero(np.isin(labels,list(EXCLUDED)) & (scores.max(axis=-1)>=threshold))
    if not len(keep):return Image.new("L",size,255)
    w,h=size
    scale=min(1,960/max(w,h))
    small=(max(1,round(w*scale)),max(1,round(h*scale)))
    sw,sh=small
    excluded=np.zeros((sh,sw),dtype=bool)
    for i in keep:
        logit=Image.fromarray(masks[i].astype(np.float32)).resize(small,Image.Resampling.BILINEAR)
        candidate=np.asarray(logit)>0
        if boxes is not None:
            cx,cy,bw,bh=boxes[i]
            x1=max(0,int((cx-bw*.53)*sw));x2=min(sw,int(np.ceil((cx+bw*.53)*sw)))
            y1=max(0,int((cy-bh*.53)*sh));y2=min(sh,int(np.ceil((cy+bh*.53)*sh)))
            if x2<=x1 or y2<=y1:continue
            # Suppress masks leaking beyond the detected object. If the low-res
            # mask is severely fragmented, use its box conservatively instead.
            region=candidate[y1:y2,x1:x2]
            if region.mean()<.30:excluded[y1:y2,x1:x2]=True
            else:excluded[y1:y2,x1:x2]|=region
        else:excluded|=candidate
    excluded=Image.fromarray(excluded.astype(np.uint8)*255)
    radius=max(1,round(max(small)*.008))
    excluded=excluded.filter(ImageFilter.MaxFilter(2*radius+1))
    return excluded.point(lambda v:255-v).resize(size,Image.Resampling.NEAREST)

class Segmenter:
    def __init__(self,path):
        import onnxruntime as ort
        options=ort.SessionOptions();options.intra_op_num_threads=4
        options.inter_op_num_threads=1;options.log_severity_level=3
        self.session=ort.InferenceSession(str(path),sess_options=options,providers=["CPUExecutionProvider"])
    def mask(self,image,rotate=False):
        image=image.convert("RGB")
        if rotate:image=image.transpose(Image.Transpose.ROTATE_180)
        w,h=image.size;scale=640/max(w,h)
        size=(max(32,round(w*scale)),max(32,round(h*scale)))
        rgb=np.asarray(image.resize(size,Image.Resampling.BILINEAR),dtype=np.float32)/255
        x=np.ascontiguousarray(((rgb-MEAN)/STD).transpose(2,0,1)[None])
        # This ONNX export declares a fixed 64x64 auxiliary mask; all pixels
        # are valid (no padding). Its feature maps resize that mask internally.
        logits,boxes,masks=self.session.run(["logits","pred_boxes","pred_masks"],{"pixel_values":x,"pixel_mask":np.ones((1,64,64),dtype=np.int64)})
        mask=mask_from_predictions(logits[0],masks[0],image.size,boxes[0])
        return mask.transpose(Image.Transpose.ROTATE_180) if rotate else mask

def generate(job,frames,model,rotate=False,progress=None):
    segmenter=Segmenter(model);folder=Path(job)/"masks";folder.mkdir()
    if progress:progress.emit("Masking foreground",done=0,total=len(frames),device="Mask inference · CPU")
    for i,frame in enumerate(frames):
        name=frame["proxy"]
        with Image.open(Path(job)/"images"/name) as im:mask=segmenter.mask(im,rotate)
        mask.save(folder/(name+".png"))
        histogram=mask.histogram()
        excluded=100*(1-histogram[255]/(mask.width*mask.height))
        if progress:progress.emit("Masking foreground",done=i+1,total=len(frames),proxy=name,masked_pct=round(excluded,1))
    return folder
