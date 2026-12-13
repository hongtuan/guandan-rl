#!/bin/bash
# guandan2026 单远程拉取脚本（仅 GitHub 主库，**无镜像**）
#
# 远程约定：origin = GitHub（唯一远程）。
#   · 默认只从 origin(GitHub) 拉
#   · 默认 --ff-only：本地没有远程的提交就 fast-forward，绝不自动造 merge commit
#   · 只在**当前分支**上执行 pull，不主动切分支（避免污染工作区）
#
# 与「双远程版」的关系：行为完全一致（rebase / merge / --create / 分叉检测 /
# 远程缺分支时优雅跳过…），只少了 github 镜像那一路（GitHub 本身就是唯一远程）。
# 双远程版模板在 scripts/templates/ 下，单远程（Gitee）版在 scripts/templates/single/ 下，
# 本套（GitHub-only）在 scripts/templates/github/ 下。
#
# HELP START
# 用法：
#   ./pull_src.sh                       # 从 origin(GitHub) 拉当前分支，fast-forward only
#   ./pull_src.sh origin main           # 显式指定 remote + branch
#   ./pull_src.sh All                   # 当前分支从所有远程拉（本项目只有 origin，等价默认）
#   ./pull_src.sh all all               # 所有远程 × 所有分支（只对当前分支实际 pull，其余只 fetch）
#   ./pull_src.sh --create origin claudeDev  # 本地没有该分支 → 从远程创建并切过去（追远程）
#   ./pull_src.sh --rebase              # 分叉时 rebase（重写本地历史）
#   ./pull_src.sh --merge               # 分叉时 merge commit（保留双方历史）
#   ./pull_src.sh -h                    # 打印本段用法
#
# 行为说明：
#   · 默认策略 --ff-only：分支分叉时**拒绝**默默操作，打印本地/远程独有 commit 数
#     + 3 个可选的下一步命令，由人决定用 rebase / merge / reset
#   · 远程缺该分支时优雅跳过，其他组合继续执行
#   · fetch 失败时跳过该远程，不中断其他远程
#   · 本地超前远程时只提示（该 push，不是该 pull）
# HELP END
#
# 行为变更：
# 2026-12-13 落地的 GitHub-only 单远程模板（只有 GitHub，无镜像；服务 guandan2026）：
#   · 从单远程（Gitee）模板派生，把唯一远程 origin 指向 GitHub
#   · --rebase / --merge / -h / --create、分叉检测等行为与双远程版**保持一致**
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

# 唯一远程
ALL_REMOTES="origin"

# 默认 ff-only；脚本内显式指定，不受用户 ~/.gitconfig 的 pull.ff / pull.rebase 影响
PULL_STRATEGY="--ff-only"
# --create：本地没有目标分支时，从远程创建并切过去
CREATE="0"

# HEAD 必须指向分支
CURRENT=$(git symbolic-ref --short HEAD 2>/dev/null) || {
    echo "ERROR: HEAD is detached, please checkout a branch first" >&2
    exit 1
}

# 参数解析：先吃 flags，再吃 positional（remote / branch）
REMOTE_ARG=""
BRANCH_ARG=""
while [ $# -gt 0 ]; do
    case "$1" in
        --rebase)
            PULL_STRATEGY="--rebase"
            shift
            ;;
        --merge|--no-ff)
            PULL_STRATEGY="--no-ff"
            shift
            ;;
        --create)
            CREATE="1"
            shift
            ;;
        -h|--help)
            show_help
            exit 0
            ;;
        -*)
            echo "ERROR: unknown flag '$1' (use --rebase / --merge / --create / -h)" >&2
            exit 1
            ;;
        *)
            if [ -z "$REMOTE_ARG" ]; then
                REMOTE_ARG="$1"
            elif [ -z "$BRANCH_ARG" ]; then
                BRANCH_ARG="$1"
            else
                echo "ERROR: too many positional args: '$REMOTE_ARG' '$BRANCH_ARG' '$1'" >&2
                exit 1
            fi
            shift
            ;;
    esac
done

REMOTE_ARG=${REMOTE_ARG:-origin}
BRANCH_ARG=${BRANCH_ARG:-$CURRENT}

# 展开远程列表
case "$REMOTE_ARG" in
    all|All|ALL)
        REMOTES=$ALL_REMOTES
        ;;
    *)
        REMOTES="$REMOTE_ARG"
        ;;
esac

# 展开分支列表（动态发现）
case "$BRANCH_ARG" in
    all|All|ALL)
        BRANCHES=$(git for-each-ref --format='%(refname:short)' refs/heads/)
        if [ -z "$BRANCHES" ]; then
            echo "ERROR: no local branches to pull" >&2
            exit 1
        fi
        ;;
    *)
        BRANCHES="$BRANCH_ARG"
        ;;
esac

PULL_FAILED=0

for remote in $REMOTES; do
    alias_name=$(get_alias_name "$remote")

    # 先拉取最新远程引用（fetch 失败 → 跳过该远程，不中断其他远程）
    echo "$(get_current_time) - Fetching $alias_name..."
    if ! fetch_out=$(git fetch "$remote" 2>&1); then
        echo "$(get_current_time) - WARN: fetch from $alias_name failed (network/auth/remote?), skipping this remote" >&2
        echo "$fetch_out" | tail -5 | sed 's/^/    /' >&2
        continue
    fi

    for branch in $BRANCHES; do
        remote_ref="refs/remotes/$remote/$branch"

        # 远程不存在该分支 → 跳过（不影响其他组合）
        if ! git show-ref --verify --quiet "$remote_ref"; then
            echo "$(get_current_time) - WARN: $branch not found on $alias_name, skipping"
            continue
        fi

        # --create：本地没有该分支 → 从远程创建并切过去（追远程开发分支）
        if [ "$CREATE" = "1" ] && ! git show-ref --verify --quiet "refs/heads/$branch"; then
            echo "$(get_current_time) - Creating local branch $branch from $alias_name/$branch..."
            if git checkout -b "$branch" "$remote/$branch"; then
                CURRENT="$branch"
            else
                echo "$(get_current_time) - ERROR: failed to create local branch $branch" >&2
                PULL_FAILED=1
                continue
            fi
        fi

        # 仅对当前分支做 git pull：脚本不主动切换分支。
        # all all 模式下，git pull origin <otherBranch> 会把 origin/<otherBranch>
        # 合并进当前分支（污染工作区），所以此处显式跳过。
        # 远程引用已由本轮 fetch 同步；如需更新其它分支，切换后再 ./pull_src.sh
        if [ "$branch" != "$CURRENT" ]; then
            echo "$(get_current_time) - Skipping $branch (not on current branch $CURRENT; run on that branch to pull)"
            continue
        fi

        # 计算 diverged 状态
        # 注：参数顺序是 "<older>..<newer>" 的语法糖，
        #     所以 "$branch..$remote_ref" 是 "remote 比 local 多的 commit 数"（local 落后数）
        #     反之 "$remote_ref..$branch" 是 "local 比 remote 多的 commit 数"（local 超前数）
        behind=$(git rev-list --count "$branch..$remote_ref" 2>/dev/null || echo 0)
        ahead=$(git rev-list --count "$remote_ref..$branch" 2>/dev/null || echo 0)

        echo "$(get_current_time) - Pulling $branch from $alias_name (strategy=$PULL_STRATEGY, ahead=$ahead, behind=$behind)..."

        if [ "$behind" -eq 0 ] && [ "$ahead" -eq 0 ]; then
            echo "$(get_current_time) - INFO: already up to date"
            continue
        fi

        if [ "$ahead" -eq 0 ] && [ "$behind" -gt 0 ]; then
            # 纯 fast-forward 场景：--ff-only / --rebase / --no-ff 都能成功
            : # 直接落到下面 git pull
        elif [ "$behind" -eq 0 ] && [ "$ahead" -gt 0 ]; then
            # 本地超前远程，无需 pull（应该 push）
            echo "$(get_current_time) - INFO: local $branch is $ahead commit(s) ahead of $alias_name, nothing to pull (use push_src.sh)"
            continue
        else
            # 双方各有所长 → 真分叉
            echo "$(get_current_time) - WARN: $branch has diverged from $alias_name:"
            echo "    local-only : $ahead commits"
            echo "    remote-only: $behind commits"
            if [ "$PULL_STRATEGY" = "--ff-only" ]; then
                echo "$(get_current_time) - ERROR: --ff-only cannot resolve diverged branches."
                echo "    Pick one of:"
                echo "      ./pull_src.sh --rebase $remote $branch   # rebase local onto remote (rewrites local history)"
                echo "      ./pull_src.sh --merge  $remote $branch   # create a merge commit (keeps both histories)"
                echo "      git pull --no-rebase  $remote $branch    # equivalent to --merge above"
                PULL_FAILED=1
                continue
            fi
            # --rebase / --no-ff 落到下面真实 git pull；冲突时 git 自己报错给用户处理
        fi

        if git pull $PULL_STRATEGY "$remote" "$branch"; then
            echo "$(get_current_time) - Pull $branch from $alias_name succeeded."
        else
            echo "$(get_current_time) - Pull $branch from $alias_name failed!" >&2
            echo "    If conflict during rebase: resolve + 'git rebase --continue' or 'git rebase --abort'"
            echo "    If conflict during merge : resolve + 'git commit' or 'git merge --abort'"
            PULL_FAILED=1
        fi
    done
done

if [ "$PULL_FAILED" = "1" ]; then
    echo "$(get_current_time) - One or more pull operations failed. See messages above." >&2
    exit 1
fi

echo "$(get_current_time) - Pull operation completed."
