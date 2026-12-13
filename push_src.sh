#!/bin/bash
# guandan2026 单远程推送脚本（仅 GitHub 主库，**无镜像**）
#
# 远程约定：origin = GitHub（唯一远程）。
#   · 只推 origin；没有镜像仓库，也就没有"推了一半"的两种状态
#   · upstream 始终指向 origin（唯一远程，必然是主库）
#   · annotated tag 一并推送（版本号的真相源是入库的 build_version，
#     tag 只是可选的发布标记，这里负责把它同步到远程）
#
# 与「双远程版」的关系：行为完全一致（--ff-only 之外的 rebase/merge、
# 分叉检测、交互式 commit、tag 幂等推送…），只少了 github 镜像那一路
# （GitHub 本身就是唯一远程，没有 Gitee 主库）。
# 双远程版模板在 scripts/templates/ 下，单远程（Gitee）版在 scripts/templates/single/ 下，
# 本套（GitHub-only）在 scripts/templates/github/ 下。
#
# HELP START
# 用法：
#   ./push_src.sh                       # 推送当前分支 + annotated tag 到 origin
#   ./push_src.sh main                  # 推送指定分支
#   ./push_src.sh claudeDev             # 推送 claudeDev
#   ./push_src.sh all                   # 推送所有本地分支
#   ./push_src.sh --force main          # 强制推送（覆盖远程历史，慎用）
#   ./push_src.sh -m "feat: xxx"        # 先 commit（消息=xxx），再 push 分支 + tag
#   ./push_src.sh --message "..." main  # 同 -m，可再指定分支
#   ./push_src.sh -h                    # 打印本段用法
#
# 交互式 commit（省 -m）：
#   有未提交改动时，TTY 下提示输入 commit 消息：
#     留空 → 用默认 "feat: add N files" / "chore: update N files"
#     输入文本 → 用你的消息
#     Ctrl+D → 取消 commit，只 push 已提交内容
#   非 TTY（CI / 管道）→ 跳过自动 commit，等价于不带 -m 的老行为。
# HELP END
#
# 行为变更：
# 2026-12-13 落地的 GitHub-only 单远程模板（只有 GitHub，无镜像；服务 guandan2026）：
#   · 从单远程（Gitee）模板派生，把唯一远程 origin 指向 GitHub
#   · -m / --message、--force、all 分支模式、交互式 commit、
#     annotated tag 幂等推送等行为与另外两套模板**保持一致**
#
# PROVENANCE: 本文件由 ../scripts/sync_git_scripts.sh 从工作区层 canonical 版本生成；直接改这里会在下次 sync 时被覆盖。

set -e
set -o pipefail

get_current_time() {
    date '+%Y-%m-%d %H:%M:%S.%3N'
}

get_alias_name() {
    case "$1" in
        origin) echo "GitHub" ;;
        *) echo "$1" ;;
    esac
}

show_help() {
    # 打印 HELP START / HELP END 之间的用法段（不依赖固定行号，改注释不会截断）
    sed -n '/^# HELP START/,/^# HELP END/p' "$0" \
        | sed '1d;$d;s/^#[[:space:]]\?//'
}

# 检查 git push 失败是否仅因 tag 已存在（幂等命中）
# 返回 0 (true): 所有 rejection 都是 "(already exists)" → 算成功
# 返回 1 (false): 有其他类型 rejection，或根本没有 rejection
# 场景: 多台开发机并行跑打包脚本创建同一个 tag（如 v0.9.38），远端已有时
# git 输出 "! [rejected] ... (already exists)" —— 这是 desired state，不是错误。
is_already_exists_only() {
    local log="$1"
    # 没有 rejection 行 → 不算（push 本来就成功，不会走到这里）
    echo "$log" | grep -q '! \[rejected\]' || return 1
    # 有 rejection，但必须全部是 (already exists)；否则返回 false
    if echo "$log" | grep '! \[rejected\]' | grep -vq '(already exists)'; then
        return 1
    fi
    return 0
}

# 唯一远程：origin（GitHub 主库）
REMOTES="origin"

# HEAD 必须指向分支
CURRENT=$(git symbolic-ref --short HEAD 2>/dev/null) || {
    echo "ERROR: HEAD is detached, please checkout a branch first" >&2
    exit 1
}

# 参数解析：支持 -m/--message, --force/-f, -h/--help, [branch|all]
COMMIT_MSG=""
FORCE=""
BRANCH_ARG=""

while [ $# -gt 0 ]; do
    case "$1" in
        -h|--help)
            show_help
            exit 0
            ;;
        -m|--message)
            [ -n "${2:-}" ] || { echo "ERROR: $1 需要参数" >&2; exit 1; }
            COMMIT_MSG="$2"
            shift 2
            ;;
        --force|-f)
            FORCE="--force"
            shift
            ;;
        --)
            # "--" 之后一律当分支名（不再解析成 flag）
            shift
            if [ $# -gt 0 ]; then
                BRANCH_ARG="$1"
                shift
            fi
            ;;
        *)
            # 第一个非 flag 参数 = 分支名
            if [ -z "$BRANCH_ARG" ]; then
                BRANCH_ARG="$1"
            else
                echo "ERROR: 多个分支参数 '$BRANCH_ARG' 和 '$1'" >&2
                exit 1
            fi
            shift
            ;;
    esac
done

BRANCH_ARG=${BRANCH_ARG:-$CURRENT}

# === Commit 阶段 ===
# 行为:
#   -m "msg"           → 用提供的 msg 自动 commit（含新增/删除的文件）
#   无 -m + 无改动     → 跳过 commit, 只 push
#   无 -m + 有改动     → 交互式提示（TTY 才提示；CI/管道自动跳过）
#                        默认值: 'feat: add N files' / 'chore: update N files'
#                        留空用默认, Ctrl+D 取消

# 检测是否有未提交改动 (modified tracked + new untracked + staged)
has_uncommitted_changes() {
    # ⚠️ unborn HEAD（仓库还没有任何 commit）时 `git diff HEAD` 会以 128 报错，
    #    退出码非 0 ⇒ 被误判成"有改动" ⇒ 后面 `git add -A` 无物可加 ⇒
    #    报出误导性的"没有 staged 改动"错误，还把分支校验的错误挡在后面。
    #    正确做法：拿空树当比较基准。
    local base="HEAD"
    if ! git rev-parse --verify --quiet HEAD >/dev/null 2>&1; then
        base=$(git hash-object -t tree /dev/null)
    fi
    ! git diff --quiet "$base" 2>/dev/null || \
    ! git diff --cached --quiet "$base" 2>/dev/null || \
    [ -n "$(git ls-files --others --exclude-standard)" ]
}

# 生成默认 commit message（基于 staged 文件状态）
generate_default_commit_msg() {
    local n_total n_added n_modified
    n_added=$(git diff --cached --name-status 2>/dev/null | grep -c '^A' || true)
    n_modified=$(git diff --cached --name-status 2>/dev/null | grep -c '^M' || true)
    n_total=$(git diff --cached --name-only 2>/dev/null | wc -l | tr -d ' ')
    if [ "$n_added" -gt 0 ] && [ "$n_modified" -eq 0 ]; then
        echo "feat: add $n_added new file(s)"
    elif [ "$n_added" -eq 0 ] && [ "$n_modified" -gt 0 ]; then
        echo "chore: update $n_modified file(s)"
    else
        echo "chore: update $n_total file(s) ($n_added new, $n_modified modified)"
    fi
}

# 交互式提示 (仅 TTY); 返回 0=有 msg, 1=跳过 commit
prompt_commit_msg() {
    # 非 TTY (CI / 管道 / heredoc) → 跳过, 行为同"无 -m + 老行为"
    if [ ! -t 0 ]; then
        echo "$(get_current_time) - INFO: stdin 不是 TTY (非交互模式), 跳过自动 commit"
        echo "       如需 commit, 请显式传 -m 'msg'"
        return 1
    fi
    local default_msg
    default_msg=$(generate_default_commit_msg)
    echo
    echo "$(get_current_time) - 有未提交改动, 请输入 commit 消息"
    echo "  默认: $default_msg"
    echo "  留空 → 用默认; 输入文本 → 用你的消息; Ctrl+C → 取消"
    printf "  msg> "
    if ! read -r user_msg; then
        # EOF (Ctrl+D) — 当作取消
        echo
        echo "$(get_current_time) - INFO: EOF, 取消 commit"
        return 1
    fi
    if [ -z "$user_msg" ]; then
        COMMIT_MSG="$default_msg"
    else
        COMMIT_MSG="$user_msg"
    fi
    return 0
}

# 实际 commit (含 git add -A + 打印 staged 列表)
do_commit() {
    local msg="$1"
    echo "$(get_current_time) - Committing: $msg"
    # add 全部文件 (tracked 修改/删除 + untracked 新增)
    # 用 -A 而不是 -u: -u 只 add 已跟踪文件的修改/删除, 不会 add 新文件
    # 安全: -A 仍遵守 .gitignore (node_modules / .venv / dist / *.log 等不会被 add)
    git add -A
    if git diff --cached --quiet; then
        echo "ERROR: git add -A 后没有 staged 改动, 没法 commit" >&2
        echo "       (检查 .gitignore 是否把要提交的文件 ignore 了)" >&2
        exit 1
    fi
    # 列出即将 commit 的文件 (含状态), 便于人工复核
    echo "$(get_current_time) - Staged files:"
    git diff --cached --name-status | sed 's/^/    /'
    git commit -m "$msg"
}

# 主调度
if [ -n "$COMMIT_MSG" ]; then
    # 用户显式给了 -m, 直接 commit
    if has_uncommitted_changes; then
        do_commit "$COMMIT_MSG"
    else
        echo "$(get_current_time) - INFO: 工作区干净, 跳过 commit"
    fi
elif has_uncommitted_changes; then
    # 无 -m 但有改动 → 交互式提示
    # 先 add (供 generate_default_commit_msg 准确数 staged 文件)
    git add -A
    if git diff --cached --quiet; then
        echo "ERROR: git add -A 后没有 staged 改动, 没法 commit" >&2
        echo "       (检查 .gitignore 是否把要提交的文件 ignore 了)" >&2
        exit 1
    fi
    echo "$(get_current_time) - Staged files:"
    git diff --cached --name-status | sed 's/^/    /'
    if prompt_commit_msg; then
        echo "$(get_current_time) - Committing: $COMMIT_MSG"
        git commit -m "$COMMIT_MSG"
    fi
    # prompt_commit_msg 返回 1 (跳过 / EOF / 非 TTY) → 不 commit, 直接 push
fi

# === 展开分支列表 ===
case "$BRANCH_ARG" in
    all|All|ALL)
        BRANCHES=$(git for-each-ref --format='%(refname:short)' refs/heads/)
        if [ -z "$BRANCHES" ]; then
            echo "ERROR: no local branches to push" >&2
            exit 1
        fi
        if [ -n "$FORCE" ]; then
            echo "$(get_current_time) - WARNING: --force with --all will overwrite remote history for EVERY branch"
            printf "Continue? [y/N] "
            read -r ans
            case "$ans" in
                y|Y|yes|YES) ;;
                *) echo "Aborted."; exit 1 ;;
            esac
        else
            echo "$(get_current_time) - INFO: --all mode will push every local branch to the remote"
        fi
        ;;
    *)
        # 本地分支必须存在，否则 push 会报 "src refspec does not match"
        if ! git show-ref --verify --quiet "refs/heads/$BRANCH_ARG"; then
            echo "ERROR: 本地分支 '$BRANCH_ARG' 不存在" >&2
            echo "       可用分支: $(git for-each-ref --format='%(refname:short)' refs/heads/ | tr '\n' ' ')" >&2
            exit 1
        fi
        BRANCHES="$BRANCH_ARG"
        ;;
esac

# === Push 分支 ===
for remote in $REMOTES; do
    alias_name=$(get_alias_name "$remote")
    for branch in $BRANCHES; do
        echo "$(get_current_time) - Pushing $branch to $alias_name..."
        # 唯一远程 ⇒ 始终带 -u：upstream 就指向 origin
        if git push $FORCE -u "$remote" "$branch"; then
            echo "$(get_current_time) - Push $branch to $alias_name succeeded."
        else
            echo "$(get_current_time) - Push $branch to $alias_name failed!" >&2
            exit 1
        fi
    done
done

# === Push git tag ===
# 只 push annotated tag（'git tag -a' 创建的）；跳过 lightweight tag（通常是临时标记）
annotated_tags=$(git for-each-ref --format='%(refname:short)' --sort='-creatordate' refs/tags/ | while read t; do
    if [ "$(git cat-file -t "$t" 2>/dev/null)" = "tag" ]; then
        echo "$t"
    fi
done)

if [ -n "$annotated_tags" ]; then
    for remote in $REMOTES; do
        alias_name=$(get_alias_name "$remote")
        echo "$(get_current_time) - Pushing annotated tags to $alias_name:"
        for tag in $annotated_tags; do
            echo "  - $tag"
        done
        # 批量 push：把 N 次 SSH 往返合并成 1 次
        # - 用 refs/tags/<tag>:refs/tags/<tag> 显式 refspec 防误删远端 tag
        # - pipefail 已开, git push 的失败不会被 sed 吞掉
        # - 批量推送失败时自动回退到逐 tag 推送, 定位是哪一个失败
        refspecs=""
        for tag in $annotated_tags; do
            refspecs="$refspecs refs/tags/$tag:refs/tags/$tag"
        done
        if batch_log=$(git push $FORCE "$remote" $refspecs 2>&1); then
            echo "$batch_log" | sed 's/^/    /'
            echo "$(get_current_time) - Push tags to $alias_name succeeded."
        elif is_already_exists_only "$batch_log"; then
            # 所有 rejection 都是 "(already exists)" → idempotent 命中, 算成功
            # 语义: 远端已有同名 tag（可能指向别的 commit）→ **不覆盖**，保持远端原样
            #       （多机并行打包撞同一 tag 时的期望行为；版本号真相源是 build_version 文件）
            # 不回显 git 的 "error: failed to push" 噪音, 只列 tag 名
            echo "$(get_current_time) - All tags already exist on $alias_name (idempotent, 未覆盖远端已有 tag)"
            echo "$batch_log" | grep '! \[rejected\]' | sed -E 's/.*\[rejected\][[:space:]]+([^[:space:]]+)[[:space:]]+->.*/    \1 (远端已有, 未覆盖)/'
        else
            echo "$(get_current_time) - Batch tag push to $alias_name failed; falling back to per-tag diagnosis" >&2
            echo "$batch_log" | sed 's/^/      /' >&2
            push_failed=0
            for tag in $annotated_tags; do
                if ! tag_log=$(git push $FORCE "$remote" "refs/tags/$tag:refs/tags/$tag" 2>&1); then
                    if echo "$tag_log" | grep -q '(already exists)'; then
                        # 单 tag 的 "already exists" 同样视作幂等（远端已有，未覆盖）
                        echo "$(get_current_time) - Tag $tag already exists on $alias_name (idempotent, 未覆盖远端已有 tag)"
                    else
                        echo "$(get_current_time) - Push tag $tag to $alias_name failed!" >&2
                        echo "$tag_log" | sed 's/^/      /' >&2
                        push_failed=1
                    fi
                fi
            done
            if [ "$push_failed" = "1" ]; then
                exit 1
            fi
        fi
    done
else
    echo "$(get_current_time) - INFO: no annotated tags to push"
fi

# === 结果汇报 ===
upstream=$(git rev-parse --abbrev-ref --symbolic-full-name '@{u}' 2>/dev/null || echo "(none)")
echo "$(get_current_time) - Push to remote repositories succeeded."
echo "$(get_current_time) - 当前分支: $CURRENT, upstream: $upstream（origin=GitHub 唯一远程）"
