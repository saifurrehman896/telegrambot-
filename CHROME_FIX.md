# Chrome User Data Directory Fix

## Problem
Chrome WebDriver was failing with error:
```
session not created: probably user data directory is already in use,
please specify a unique value for --user-data-dir argument
```

## Root Cause
Multiple Chrome instances were trying to use the same default user data directory, causing conflicts when multiple verifications run simultaneously or in quick succession.

## Solution Implemented

### 1. Unique Directory per Session
Each Chrome driver instance now gets a **UUID-based unique directory**:

```python
unique_id = str(uuid.uuid4())[:8]
user_data_dir = os.path.join(tempfile.gettempdir(), f"chrome_data_{unique_id}")
os.makedirs(user_data_dir, exist_ok=True)
```

### 2. Stored for Cleanup
The directory path is stored in the driver object:
```python
driver.user_data_dir = user_data_dir
```

### 3. Automatic Cleanup
After each session, the temp directory is removed:
```python
user_data_dir = getattr(driver, 'user_data_dir', None)
driver.quit()
if user_data_dir and os.path.exists(user_data_dir):
    shutil.rmtree(user_data_dir, ignore_errors=True)
```

### 4. Additional Chrome Flags
Added for better resource management:
- `--single-process` - Reduce resource usage
- `--disable-features=VizDisplayCompositor` - Improve headless stability

## Files Modified
- `bot.py` - Updated `get_driver()`, `scrape_replies()`, and `check_retweet()` functions

## Testing
After applying this fix:
1. Restart the bot: `python bot.py`
2. Create a task: `/add_task <url> <reward>`
3. Click "Verify" button
4. Chrome should start successfully without conflicts

## Benefits
- ✅ No more user data directory conflicts
- ✅ Multiple concurrent verifications supported
- ✅ Automatic cleanup (no disk space bloat)
- ✅ Better resource management
- ✅ More stable Chrome sessions

## Location of Temp Directories
Chrome temp directories are created in:
- **Linux**: `/tmp/chrome_data_<uuid>/`
- **macOS**: `/var/folders/.../chrome_data_<uuid>/`
- **Windows**: `%TEMP%\chrome_data_<uuid>\`

They are automatically removed after each verification.
