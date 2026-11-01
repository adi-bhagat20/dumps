import io
import os
import shutil
import uuid
import logging
from typing import List
from datetime import datetime, timezone
from fastapi import APIRouter, UploadFile, File, Form, HTTPException, status
from PIL import Image
import pillow_heif

from app.database import get_db
from app.config import settings
from app.services.storage import storage_service

# Register HEIC opener with Pillow
pillow_heif.register_heif_opener()

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/uploads", tags=["uploads"])

ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".heic"}

@router.post("")
async def upload_folder(
    folder_name: str = Form("Photos"),
    files: List[UploadFile] = File(...)
):
    """
    Uploads a batch/folder of photos.
    Converts HEIC images to JPEG on upload.
    Saves image files to local storage and metadata to MongoDB.
    """
    if not files:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No files provided in upload request."
        )

    db = get_db()
    upload_id = str(uuid.uuid4())
    saved_files = []

    for file in files:
        filename = file.filename or "photo.jpg"
        ext = os.path.splitext(filename)[1].lower()

        if ext not in ALLOWED_EXTENSIONS:
            logger.info(f"Skipping unsupported non-image file: {filename}")
            continue

        if ext == ".heic":
            # Stream HEIC to a temp file on disk, convert from disk to JPEG, then upload & clean up
            try:
                upload_dir = storage_service.get_upload_dir(upload_id)
                temp_heic_path = upload_dir / f"temp_{uuid.uuid4().hex}.heic"
                
                # Stream uploaded HEIC in 64KB chunks directly to disk
                with open(temp_heic_path, "wb") as f_out:
                    shutil.copyfileobj(file.file, f_out, length=65536)

                base_name = os.path.splitext(os.path.basename(filename))[0]
                storage_filename = f"{base_name}_{uuid.uuid4().hex[:6]}.jpg"
                target_jpeg_path = upload_dir / storage_filename

                # Open and convert to JPEG directly from disk without loading full raw file in Python RAM
                with Image.open(temp_heic_path) as img:
                    rgb_img = img.convert("RGB")
                    rgb_img.save(target_jpeg_path, format="JPEG", quality=90)

                # Delete temporary HEIC file immediately
                temp_heic_path.unlink(missing_ok=True)

                size_bytes = target_jpeg_path.stat().st_size
                storage_key = f"{upload_id}/{storage_filename}"
                content_type = "image/jpeg"

                # Stream converted JPEG from disk to Cloudflare R2
                if storage_service.is_cloud:
                    try:
                        storage_service.s3_client.upload_file(
                            Filename=str(target_jpeg_path),
                            Bucket=storage_service.bucket_name,
                            Key=storage_key,
                            ExtraArgs={"ContentType": content_type}
                        )
                        logger.debug(f"Streamed converted {storage_key} to Cloudflare R2.")
                    except Exception as e:
                        logger.error(f"Failed to stream {storage_key} to R2: {e}")
            except Exception as e:
                logger.error(f"Failed HEIC conversion for {filename}: {e}")
                continue
        else:
            base_name = os.path.splitext(os.path.basename(filename))[0]
            storage_filename = f"{base_name}_{uuid.uuid4().hex[:6]}{ext}"
            content_type = file.content_type or "image/jpeg"
            
            # Stream directly in chunks to disk & R2 without loading bytes into Python memory
            storage_key, size_bytes = storage_service.save_upload_file(
                upload_id, storage_filename, file, content_type
            )

        saved_files.append({
            "filename": storage_filename,
            "original_name": os.path.basename(filename),
            "storage_key": storage_key,
            "content_type": content_type,
            "size_bytes": size_bytes
        })

        import gc
        gc.collect()

    if not saved_files:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No valid image files (JPG, PNG, HEIC) found in the upload."
        )

    # Insert upload document into MongoDB
    upload_doc = {
        "_id": upload_id,  # store string ID for clean retrieval
        "user_id": settings.DEFAULT_USER_ID,
        "folder_name": folder_name,
        "file_count": len(saved_files),
        "files": saved_files,
        "created_at": datetime.now(timezone.utc)
    }

    await db.uploads.insert_one(upload_doc)
    logger.info(f"Created upload {upload_id} with {len(saved_files)} image files.")

    return {
        "upload_id": upload_id,
        "folder_name": folder_name,
        "file_count": len(saved_files)
    }
