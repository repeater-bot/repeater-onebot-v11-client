# 服务端配置
from .net_config import net_config

# ==== CHAT API ==== #
CHAT_ROUTE = "/generate/chat/completion"
BREAK_CHAT_TASK_ROUTE = "/generate/chat/break"
GET_CHAT_BUFFER_ROUTE = "/generate/chat/buffer"

# ==== IMAGE API ==== #
IMAGE_ROUTE = "/generate/image/generate"

# ==== Embedings API ==== #
SIMILARITY_ROUTE = "/generate/similarity"
VECTORS_ROUTE = "/generate/vectors"

# ==== CONTEXT API ==== #
GET_CONTEXT_ROUTE = "/userdata/context/get"
GET_CONTEXT_PAIRS_ROUTE = "/userdata/context/get_pairs"
GET_CONTEXT_LENGTH_ROUTE = "/userdata/context/length"
SET_CONTEXT_ROUTE = "/userdata/context/set"
ROLE_STRUCTRUE_ROUTE = "/userdata/context/structure_check/role"
INJECT_CONTEXT_ROUTE = "/userdata/context/inject"
WIHTDRAW_CONTEXT_ROUTE = "/userdata/context/withdraw"

# ==== PROMPT API ==== #
SET_PROMPT_ROUTE = "/userdata/prompt/set"
GET_PROMPT_ROUTE = "/userdata/prompt/get"
RENDER_PROMPT_ROUTE = "/userdata/prompt/render"

# ==== CONFIG API ==== #
SET_CONFIG_ROUTE = "/userdata/config/set"
GET_CONFIG_ROUTE = "/userdata/config/get"
REMOVE_CONFIG_KEY_ROUTE = "/userdata/config/delkey"

# ==== MODEL API ==== #
GET_MODEL_LIST = "/models"
PING_PROVIDER = "/ping_provider"
REFRESH = "/models_refresh"

# ==== Download User Data File ==== #
DOWNLOAD_USER_DATA_FILE_ROUTE = "/userdata/file"
PACKAGE_USER_SPACE_ROUTE = "/userdata/package_space"

# ==== Request Log API ==== #
REQUEST_LOG_ROUTE = "/request_log"
REQUEST_LOG_STREAM_ROUTE = "/request_log/stream"

# ==== RENDER API ==== #
TEXT_RENDER_ROUTE = "/render"

# ==== TEMPLATE RENDER API ==== #
TEMPLATE_RENDER = "/template/render"

# ==== VERSION API ==== #
VERSION_ROUTE = "/version"

# ==== ALIVED API ==== #
ALIVED_ROUTE = "/alived"
ALIVED_TIME = "/alived/time"
ALIVED_TIME_S = "/alived/time/s"
ALIVED_TIME_MS = "/alived/time/ms"
ALIVED_TIME_US = "/alived/time/us"
ALIVED_TIME_NS = "/alived/time/ns"

# ==== WATERMARK API ==== #
WATERMARK_ENCODE_ROUTE = "/watermark/encode"
WATERMARK_DECODE_ROUTE = "/watermark/decode"

# ==== WORKSPACE API ==== #
WORKSPACE_GET_FILE_ROUTE = "/workspace/get_file"
WORKSPACE_GET_TEXT_ROUTE = "/workspace/get_text"
WORKSPACE_LIST_DIR_ROUTE = "/workspace/list_dir"
WORKSPACE_GLOB_ROUTE = "/workspace/glob"
WORKSPACE_REMATCH_ROUTE = "/workspace/rematch"
WORKSPACE_GET_INFO_ROUTE = "/workspace/get_info"
WORKSPACE_HASH_ROUTE = "/workspace/hash"
WORKSPACE_DU_ROUTE = "/workspace/du"
WORKSPACE_TREE_ROUTE = "/workspace/tree"
WORKSPACE_COPY_RANGE_ROUTE = "/workspace/copy_range"
WORKSPACE_EXISTS_ROUTE = "/workspace/exists"
WORKSPACE_IS_FILE_ROUTE = "/workspace/is_file"
WORKSPACE_IS_DIR_ROUTE = "/workspace/is_dir"
WORKSPACE_WRITE_FILE_ROUTE = "/workspace/write_file"
WORKSPACE_MKDIR_ROUTE = "/workspace/mkdir"
WORKSPACE_MOVE_ROUTE = "/workspace/move"
WORKSPACE_COPY_ROUTE = "/workspace/copy"
WORKSPACE_DELETE_ROUTE = "/workspace/delete"
WORKSPACE_APPEND_ROUTE = "/workspace/append"
WORKSPACE_TRUNCATE_ROUTE = "/workspace/truncate"
WORKSPACE_TOUCH_ROUTE = "/workspace/touch"
WORKSPACE_EDIT_ROUTE = "/workspace/edit"

# ==== SQLITE API ==== #
SQLITE_CREATE_ROUTE = "/data_server/sqlite/create"
SQLITE_OPEN_ROUTE = "/data_server/sqlite/open"
SQLITE_LIST_ROUTE = "/data_server/sqlite/list"
SQLITE_EXECUTE_ROUTE = "/data_server/sqlite/{sqlite_id}/execute"
SQLITE_CLOSE_ROUTE = "/data_server/sqlite/{sqlite_id}"

# ==== CONFIG ==== #
REPEATER_DEBUG_MODE: bool = net_config.repeater_debug_mode # 是否开启调试模式，调试模式下，将直接返回消息内容，而不进行后端访问操作

