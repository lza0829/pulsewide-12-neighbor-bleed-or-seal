`timescale 1ns/1ps
// 邻路密封矩阵试验台：
//   样本 0 邻障落乙路高端   fault_at=6  （乙路高电平段内）
//   样本 1 邻障落乙路低端   fault_at=14 （乙路低电平段内）
//   样本 2 邻障落死区空隙   fault_at=17 （死区同低空隙）
//   样本 3 双路皆净对照     fault_at=-1 （全程无故障）
// 每个样本分别在 seal_mode=1（密封不动）与 0（被串清零）下跑 48 拍，逐拍输出
// NB_BEAT；样本末了输出 NB_SUM。最后再跑一遍冷启动现场 NB_COLD：不显式拨
// seal_mode，直接用 rtl/active_neighbor.vh 里的 NEIGHBOR_SEAL_DEFAULT，验证
// 仿真现场确实按落盘口径复现。
//
// 采样约定与 harness.neighbor_seal.simulate 逐拍一致：复位释放后先让死区插入
// 在上电电平上稳定三拍（使能为低、计数不动），随后每拍在时钟沿后 #1 采样。
//
// 试验台自身按题面两种口径自检：
//   - 密封不动：故障窗内乙路戳记必须等于故障拍原值，b_frozen=1、b_wiped=0；
//   - 被串清零：故障窗内乙路戳记必须为 0，b_wiped=1、b_frozen=0；
//   - 双路皆净对照：整个窗口 b_frozen=b_wiped=0，戳记照常累计且大于零。
// 任何一拍脱节即记错误并输出 NB_FAIL；全部通过才打印 TB_PASS seal matrix。
`include "active_neighbor.vh"

module tb_pwm_neighbor;
    reg clk = 0;
    reg rst_n = 0;
    reg enable = 0;
    reg fault_pulse = 0;
    reg clear_fault = 0;
    reg seal_mode = `NEIGHBOR_SEAL_DEFAULT;
    reg [7:0] period_cfg = 8'd12;
    reg [7:0] duty_cfg = 8'd4;
    reg [3:0] dead_cfg = 4'd1;

    always #5 clk = ~clk;

    wire pwm_p, pwm_n, wrap_out, sticky, a_seen, b_seen, batch_reject;
    wire [7:0] count_out, rise_count, b_stamp;
    wire b_frozen, b_wiped;
    wire [3:0] accepted_id;

    pwm_top dut (
        .clk(clk), .rst_n(rst_n), .enable(enable),
        .load_pulse(1'b1), .period_cfg(period_cfg), .duty_cfg(duty_cfg), .dead_cfg(dead_cfg),
        .fault_pulse(fault_pulse), .clear_fault(clear_fault),
        .pwm_p(pwm_p), .pwm_n(pwm_n), .count_out(count_out), .wrap_out(wrap_out),
        .rise_count(rise_count), .sticky(sticky), .a_seen(a_seen), .b_seen(b_seen),
        .accepted_id(accepted_id), .batch_reject(batch_reject),
        .seal_mode(seal_mode), .b_stamp(b_stamp), .b_frozen(b_frozen), .b_wiped(b_wiped)
    );

    integer errors;
    integer beat_count;

    // 复位 + 上电电平稳定：使能为低跑满三拍，再放开窗口。
    task automatic arm;
        begin
            fault_pulse = 1'b0;
            clear_fault = 1'b0;
            rst_n = 1'b0;
            enable = 1'b0;
            repeat (2) @(negedge clk);
            @(negedge clk);
            rst_n = 1'b1;
            repeat (3) @(posedge clk);
            @(negedge clk);
        end
    endtask

    task automatic run_case;
        input integer cid;
        input integer mode;
        input integer fat;
        input integer hold;
        input integer wlen;
        integer b;
        integer pre;
        begin
            seal_mode = mode[0];
            arm;
            pre = 0;
            enable = 1'b1;
            for (b = 0; b < wlen; b = b + 1) begin
                fault_pulse = (fat >= 0 && b == fat);
                clear_fault = (fat >= 0 && hold > 0 && b == fat + hold);
                @(posedge clk);
                #1;
                $display("NB_BEAT cid=%0d mode=%0d b=%0d cnt=%0d p=%0b n=%0b fw=%0b bst=%0d frz=%0b wip=%0b arise=%0d",
                         cid, mode, b, count_out, pwm_p, pwm_n, sticky,
                         b_stamp, b_frozen, b_wiped, rise_count);
                if (fat >= 0 && b == fat)
                    pre = b_stamp;
                if (fat >= 0 && b > fat && b <= fat + hold) begin
                    if (mode == 1) begin
                        if (b_stamp !== pre[7:0] || b_frozen !== 1'b1 || b_wiped !== 1'b0) begin
                            $display("NB_FAIL cid=%0d mode=seal b=%0d bst=%0d want=%0d frz=%0b wip=%0b",
                                     cid, b, b_stamp, pre, b_frozen, b_wiped);
                            errors = errors + 1;
                        end
                    end else begin
                        if (b_stamp !== 8'd0 || b_wiped !== 1'b1 || b_frozen !== 1'b0) begin
                            $display("NB_FAIL cid=%0d mode=bleed b=%0d bst=%0d frz=%0b wip=%0b",
                                     cid, b, b_stamp, b_frozen, b_wiped);
                            errors = errors + 1;
                        end
                    end
                end else if (!(fat >= 0 && b <= fat)) begin
                    if (b_frozen !== 1'b0 || b_wiped !== 1'b0) begin
                        $display("NB_FAIL cid=%0d mode=%0d b=%0d 窗口外仍有标记 frz=%0b wip=%0b",
                                 cid, mode, b, b_frozen, b_wiped);
                        errors = errors + 1;
                    end
                end
            end
            $display("NB_SUM cid=%0d mode=%0d bst=%0d frz=%0b wip=%0b arise=%0d",
                     cid, mode, b_stamp, b_frozen, b_wiped, rise_count);
            if (fat < 0 && b_stamp == 8'd0) begin
                $display("NB_FAIL cid=%0d 双路皆净对照戳记未累计", cid);
                errors = errors + 1;
            end
            beat_count = beat_count + 1;
        end
    endtask

    // 冷启动现场：用头文件默认口径复跑故障落乙路高端样本，不打逐拍行。
    task automatic run_cold;
        integer b;
        integer pre;
        integer fat;
        integer hold;
        begin
            fat = 6;
            hold = 10;
            seal_mode = `NEIGHBOR_SEAL_DEFAULT;
            arm;
            pre = 0;
            enable = 1'b1;
            for (b = 0; b < 48; b = b + 1) begin
                fault_pulse = (b == fat);
                clear_fault = (b == fat + hold);
                @(posedge clk);
                #1;
                if (b == fat)
                    pre = b_stamp;
                if (b == fat + hold / 2) begin
                    $display("NB_COLD cid=0 default=%0d bst=%0d frz=%0b wip=%0b",
                             `NEIGHBOR_SEAL_DEFAULT, b_stamp, b_frozen, b_wiped);
                    if (`NEIGHBOR_SEAL_DEFAULT == 1) begin
                        if (b_stamp !== pre[7:0] || b_frozen !== 1'b1) begin
                            $display("NB_FAIL cold seal bst=%0d want=%0d frz=%0b", b_stamp, pre, b_frozen);
                            errors = errors + 1;
                        end
                    end else if (b_stamp !== 8'd0 || b_wiped !== 1'b1) begin
                        $display("NB_FAIL cold bleed bst=%0d wip=%0b", b_stamp, b_wiped);
                        errors = errors + 1;
                    end
                end
            end
        end
    endtask

    initial begin
        errors = 0;
        beat_count = 0;
        $display("NEIGHBOR_HEADER caliber=%s default=%0d", `NEIGHBOR_CALIBER, `NEIGHBOR_SEAL_DEFAULT);
        $display("NB_MATRIX_START ids=0:b_high,1:b_low,2:dead_gap,3:clean beats=48");
        // 故障落乙路高端
        run_case(0, 0,  6, 10, 48);
        run_case(0, 1,  6, 10, 48);
        // 故障落乙路低端
        run_case(1, 0, 14, 10, 48);
        run_case(1, 1, 14, 10, 48);
        // 故障落死区同低空隙
        run_case(2, 0, 17, 10, 48);
        run_case(2, 1, 17, 10, 48);
        // 双路皆净对照
        run_case(3, 0, -1, 0, 48);
        run_case(3, 1, -1, 0, 48);
        // 冷启动现场按落盘默认口径复现
        run_cold;

        if (errors == 0 && beat_count == 8) begin
            $display("TB_PASS seal matrix cases=4 modes=2 beats=48 records=%0d", beat_count);
        end else begin
            $display("TB_FAIL seal matrix errors=%0d records=%0d", errors, beat_count);
        end
        $finish;
    end
endmodule
